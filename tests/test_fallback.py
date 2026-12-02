"""Model fallback, reasoning settings, key check and /cost summary. No real model calls."""

from __future__ import annotations

import threading
import time

import httpx
import openai
import pytest
from langchain_core.messages import HumanMessage

from agent.llm import (
    ApiKeyError,
    CostTracker,
    ModelTimeoutError,
    OpenRouterLLM,
    UsageRecord,
    build_chat_model,
    cost_summary,
    describe_error,
    should_switch_model,
    verify_api_key,
)
from agent.models import ModelChoice, Price
from agent.nodes import GuardVerdict, StructuredOutputError, structured_call
from tests.conftest import FakeChat


def _status_error(
    cls: type[openai.APIStatusError], status: int
) -> openai.APIStatusError:
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    return cls("err", response=httpx.Response(status, request=request), body=None)


def _choice(*ids: str) -> ModelChoice:
    first, *rest = (ModelChoice("writer", i, Price(), Price()) for i in ids)
    return ModelChoice(
        "writer", first.model_id, Price(), Price(), fallbacks=tuple(rest)
    )


def _llm(chats: dict[str, FakeChat], *ids: str):
    warnings: list[str] = []
    built: list[str] = []

    def factory(api_key: str, choice: ModelChoice) -> FakeChat:
        built.append(choice.model_id)
        return chats[choice.model_id]

    tracker = CostTracker()
    llm = OpenRouterLLM(
        "test-key", _choice(*ids), tracker, chat_factory=factory, warn=warnings.append
    )
    return llm, tracker, warnings, built


@pytest.mark.parametrize("status", [429, 402, 404, 500, 503])
def test_switches_to_next_model_on_status_error(status: int) -> None:
    cls = openai.RateLimitError if status == 429 else openai.APIStatusError
    chats = {
        "a/one:free": FakeChat(error=_status_error(cls, status)),
        "b/two:free": FakeChat(content="ok"),
    }
    llm, tracker, warnings, _ = _llm(chats, "a/one:free", "b/two:free")

    assert llm.invoke([HumanMessage("hi")], node="write_report") == "ok"
    assert warnings == ["[WARN] Switching model: a/one:free -> b/two:free"]
    assert llm.choice.model_id == "b/two:free"
    assert [r.model for r in tracker.records] == ["b/two:free"]


def test_last_model_error_is_raised_when_all_fail() -> None:
    error = _status_error(openai.RateLimitError, 429)
    chats = {"a/one:free": FakeChat(error=error), "b/two:free": FakeChat(error=error)}
    llm, _, warnings, _ = _llm(chats, "a/one:free", "b/two:free")
    with pytest.raises(openai.RateLimitError):
        llm.invoke([HumanMessage("hi")], node="write_report")
    assert len(warnings) == 1
    assert "(429)" in describe_error(error)


@pytest.mark.parametrize(
    "exc",
    [
        _status_error(openai.AuthenticationError, 401),
        openai.APIConnectionError(request=httpx.Request("POST", "https://x")),
        RuntimeError("bug"),
    ],
)
def test_does_not_switch_when_another_model_cannot_help(exc: BaseException) -> None:
    assert not should_switch_model(exc)
    chats = {"a/one:free": FakeChat(error=exc), "b/two:free": FakeChat()}
    llm, _, warnings, _ = _llm(chats, "a/one:free", "b/two:free")
    with pytest.raises(type(exc)):
        llm.invoke([HumanMessage("hi")], node="input_guard")
    assert warnings == []


def test_reset_model_goes_back_to_first_choice() -> None:
    chats = {
        "a/one:free": FakeChat(error=_status_error(openai.RateLimitError, 429)),
        "b/two:free": FakeChat(),
    }
    llm, _, _, built = _llm(chats, "a/one:free", "b/two:free")
    llm.invoke([HumanMessage("hi")], node="x")
    assert llm.fallback_ids() == []
    llm.reset_model()
    assert llm.choice.model_id == "a/one:free"
    assert llm.fallback_ids() == ["b/two:free"]
    assert built == ["a/one:free", "b/two:free", "a/one:free"]


def test_structured_call_switches_model_after_two_invalid_replies() -> None:
    good = '{"intent": "audit", "injection": false, "reason": "audit"}'
    chats = {
        "a/one:free": FakeChat(content="no json"),
        "b/two:free": FakeChat(content=good),
    }
    llm, _, warnings, _ = _llm(chats, "a/one:free", "b/two:free")

    verdict = structured_call(llm, [HumanMessage("audit x.html")], GuardVerdict, "g")

    assert verdict.in_scope is True
    assert len(chats["a/one:free"].calls) == 2
    assert len(chats["b/two:free"].calls) == 1
    assert len(warnings) == 1


def test_structured_call_fails_clearly_when_no_model_left() -> None:
    chats = {"a/one:free": FakeChat(content="no json")}
    llm, _, _, _ = _llm(chats, "a/one:free")
    with pytest.raises(StructuredOutputError, match="invalid JSON twice"):
        structured_call(llm, [HumanMessage("x")], GuardVerdict, "input_guard")
    assert len(chats["a/one:free"].calls) == 2


def test_reasoning_setting_is_sent_to_openrouter() -> None:
    chat = build_chat_model("k", "nvidia/x:free", reasoning={"enabled": False})
    assert chat.extra_body == {
        "usage": {"include": True},
        "reasoning": {"enabled": False},
    }


def _key_client(status: int) -> tuple[httpx.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json={"data": {}})

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_verify_api_key_accepts_valid_key() -> None:
    client, seen = _key_client(200)
    verify_api_key("good-key", client=client)
    assert seen[0].url.path == "/api/v1/key"
    assert seen[0].headers["Authorization"] == "Bearer good-key"


def test_verify_api_key_rejects_wrong_key_in_one_line() -> None:
    client, _ = _key_client(401)
    with pytest.raises(ApiKeyError) as info:
        verify_api_key("wrong-key", client=client)
    message = str(info.value)
    assert "(401)" in message
    assert "OPENROUTER_API_KEY" in message
    assert "wrong-key" not in message
    assert "\n" not in message


def test_verify_api_key_network_error_is_clear() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ApiKeyError, match="network"):
        verify_api_key("k", client=client)


def test_cost_summary_groups_by_node_and_model() -> None:
    records = [
        UsageRecord("input_guard", "nvidia/a:free", 200, 30, 0.0, 0.00001),
        UsageRecord("content_guard", "nvidia/a:free", 900, 40, 0.0, 0.00005),
        UsageRecord("input_guard", "nvidia/a:free", 210, 35, 0.0, 0.00001),
    ]
    lines = cost_summary(records).splitlines()
    assert lines[0].split()[:3] == ["node", "model", "calls"]
    guard_line = next(line for line in lines if line.startswith("input_guard"))
    assert guard_line.split()[2:5] == ["2", "410", "65"]
    assert lines[-1].startswith("Session: [COST] total $0.000000")
    assert "calls 3" in lines[-1]


def test_cost_summary_empty_session() -> None:
    assert "No model calls yet" in cost_summary([])


# --- wall-clock timeout ----------------------------------------------------------------


class SlowChat(FakeChat):
    """A model that never answers until released: stands in for a hung call."""

    def __init__(self) -> None:
        super().__init__()
        self.release = threading.Event()

    def invoke(self, messages):  # type: ignore[override]
        self.release.wait(5)
        return super().invoke(messages)


def test_slow_model_times_out_and_switches_to_the_next_model() -> None:
    slow = SlowChat()
    chats = {"a/slow:free": slow, "b/fast:free": FakeChat(content="ok")}
    llm, tracker, warnings, _ = _llm(chats, "a/slow:free", "b/fast:free")
    llm.timeout_s = 0.2
    started = time.monotonic()
    try:
        assert llm.invoke([HumanMessage("hi")], node="write_report") == "ok"
    finally:
        slow.release.set()
    assert time.monotonic() - started < 2
    assert warnings == [
        "[WARN] a/slow:free did not answer within 0.2s",
        "[WARN] Switching model: a/slow:free -> b/fast:free",
    ]
    # Only the call that answered is recorded.
    assert [r.model for r in tracker.records] == ["b/fast:free"]


def test_timeout_on_the_last_model_is_one_clear_error() -> None:
    slow = SlowChat()
    llm, tracker, _, _ = _llm({"a/slow:free": slow}, "a/slow:free")
    llm.timeout_s = 0.2
    try:
        with pytest.raises(ModelTimeoutError) as caught:
            llm.invoke([HumanMessage("hi")], node="answer_question")
    finally:
        slow.release.set()
    assert describe_error(caught.value).startswith(
        "The model did not answer within 0.2s - "
    )
    assert tracker.records == []


def test_timeout_per_role() -> None:
    tracker = CostTracker()

    def make(role: str) -> OpenRouterLLM:
        choice = ModelChoice(role, "x/y:free", Price(), Price())
        return OpenRouterLLM("k", choice, tracker, chat_factory=lambda k, c: FakeChat())

    assert make("guard").timeout_s == 30
    assert make("writer").timeout_s == 60
    assert make("evaluator").timeout_s == 60


def test_errors_inside_the_deadline_thread_reach_the_caller() -> None:
    error = _status_error(openai.RateLimitError, 429)
    llm, _, _, _ = _llm({"a/one:free": FakeChat(error=error)}, "a/one:free")
    with pytest.raises(openai.RateLimitError):
        llm.invoke([HumanMessage("hi")], node="write_report")
    assert should_switch_model(ModelTimeoutError("m", 1))
