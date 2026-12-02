"""Model fallback, reasoning settings, key check and /cost summary. No real model calls."""

from __future__ import annotations

import httpx
import openai
import pytest
from langchain_core.messages import HumanMessage

from agent.llm import (
    ApiKeyError,
    CostTracker,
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
