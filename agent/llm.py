"""OpenRouter chat client: per-call cost records, the MAX_COST_USD budget, model fallback."""

from __future__ import annotations

import contextvars
import functools
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
import openai
from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI

from agent.models import DEFAULT_BASE_URL, ModelChoice

DEFAULT_MAX_COST_USD = 0.50
APP_TITLE = "LP Auditor Agent"


class BudgetExceededError(Exception):
    """The next LLM call would exceed MAX_COST_USD for the current task."""


class ApiKeyError(Exception):
    """The OpenRouter API key is missing, rejected, or could not be checked."""


@dataclass(frozen=True)
class UsageRecord:
    node: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    theoretical_cost_usd: float


@dataclass
class CostTracker:
    """Keeps every call record of the session and enforces the per-task budget."""

    max_cost_usd: float = DEFAULT_MAX_COST_USD
    records: list[UsageRecord] = field(default_factory=list)
    _task_start: int = 0

    def start_task(self) -> None:
        self._task_start = len(self.records)

    def task_records(self) -> list[UsageRecord]:
        return self.records[self._task_start :]

    def add(self, record: UsageRecord) -> None:
        self.records.append(record)

    def reset(self) -> None:
        """Forget the whole session (the /new command)."""
        self.records.clear()
        self._task_start = 0

    def check_budget(self) -> None:
        """Stop before a call that would push the task over MAX_COST_USD.

        The next call is estimated at the cost of the most expensive call so far in the task.
        """
        task = self.task_records()
        spent = sum(r.cost_usd for r in task)
        estimate = max((r.cost_usd for r in task), default=0.0)
        if spent + estimate > self.max_cost_usd:
            raise BudgetExceededError(
                f"Cost limit reached (${spent:.4f} of ${self.max_cost_usd:.2f}) "
                "- raise MAX_COST_USD in .env or start a smaller task"
            )


def cost_line(records: Sequence[UsageRecord]) -> str:
    total = sum(r.cost_usd for r in records)
    theoretical = sum(r.theoretical_cost_usd for r in records)
    tokens_in = sum(r.prompt_tokens for r in records)
    tokens_out = sum(r.completion_tokens for r in records)
    return (
        f"[COST] total ${total:.6f} (theoretical ${theoretical:.6f}) "
        f"| tokens in {tokens_in} / out {tokens_out} | calls {len(records)}"
    )


def cost_summary(records: Sequence[UsageRecord]) -> str:
    """Session cost and tokens, grouped by node and model (the /cost command)."""
    if not records:
        return "No model calls yet in this session.\n" + cost_line(records)
    groups: dict[tuple[str, str], list[UsageRecord]] = {}
    for record in records:
        groups.setdefault((record.node, record.model), []).append(record)
    node_w = max(len("node"), *(len(n) for n, _ in groups))
    model_w = max(len("model"), *(len(m) for _, m in groups))
    header = (
        f"{'node':<{node_w}}  {'model':<{model_w}}  {'calls':>5}  {'in':>7}  "
        f"{'out':>7}  {'cost_usd':>10}  {'theoretical':>11}"
    )
    lines = [header]
    for (node, model), group in groups.items():
        lines.append(
            f"{node:<{node_w}}  {model:<{model_w}}  {len(group):>5}  "
            f"{sum(r.prompt_tokens for r in group):>7}  "
            f"{sum(r.completion_tokens for r in group):>7}  "
            f"{sum(r.cost_usd for r in group):>10.6f}  "
            f"{sum(r.theoretical_cost_usd for r in group):>11.6f}"
        )
    return "\n".join([*lines, "Session: " + cost_line(records)])


def build_chat_model(
    api_key: str,
    model_id: str,
    base_url: str = DEFAULT_BASE_URL,
    reasoning: dict[str, Any] | None = None,
) -> ChatOpenAI:
    """A ChatOpenAI client pointed at OpenRouter, with usage accounting turned on."""
    extra_body: dict[str, Any] = {"usage": {"include": True}}
    if reasoning is not None:
        extra_body["reasoning"] = dict(reasoning)
    return ChatOpenAI(
        model=model_id,
        api_key=api_key,
        base_url=base_url,
        timeout=60,
        max_retries=0,
        extra_body=extra_body,
        default_headers={"X-Title": APP_TITLE},
    )


ChatFactory = Callable[[str, ModelChoice], Any]


def default_chat_factory(api_key: str, choice: ModelChoice) -> ChatOpenAI:
    return build_chat_model(api_key, choice.model_id, reasoning=choice.reasoning)


# Wall-clock limit for one model call, per role. The httpx `timeout` is per read, and
# OpenRouter keeps slow requests alive with whitespace, so a call could otherwise hang
# for many minutes. A yes/no guard needs far less time than a report.
ROLE_TIMEOUTS_S: dict[str, float] = {"guard": 30.0}
DEFAULT_TIMEOUT_S = 60.0


class ModelTimeoutError(Exception):
    """A model call did not finish within its wall-clock limit."""

    def __init__(self, model_id: str, seconds: float) -> None:
        super().__init__(f"{model_id} did not answer within {seconds:g}s")
        self.model_id = model_id
        self.seconds = seconds


def call_with_deadline[T](fn: Callable[[], T], seconds: float, model_id: str) -> T:
    """Run fn in a daemon thread and give up after `seconds`.

    A daemon thread, so an abandoned call never blocks the program from exiting; the
    current context is copied into it so LangSmith keeps the call inside the graph run.
    The abandoned call is not recorded: OpenRouter reports cost only in the response.
    """
    outcome: dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller thread
            outcome["error"] = exc

    context = contextvars.copy_context()
    worker = threading.Thread(target=context.run, args=(run,), daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise ModelTimeoutError(model_id, seconds)
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def should_switch_model(exc: BaseException) -> bool:
    """Errors where another model may succeed: rate limit, credit, model/provider errors,
    and a model that does not answer in time.

    A rejected key, a lost network or the budget fail the same way on every model.
    """
    if isinstance(exc, openai.AuthenticationError):
        return False
    return isinstance(
        exc, (openai.APIStatusError, openai.APITimeoutError, ModelTimeoutError)
    )


class OpenRouterLLM:
    """Runs chat calls for one role, records the cost of each call, falls back on errors."""

    def __init__(
        self,
        api_key: str,
        choice: ModelChoice,
        tracker: CostTracker,
        chat_factory: ChatFactory | None = None,
        warn: Callable[[str], None] = print,
        timeout_s: float | None = None,
    ) -> None:
        self.tracker = tracker
        self.warn = warn
        self.timeout_s = (
            timeout_s
            if timeout_s is not None
            else ROLE_TIMEOUTS_S.get(choice.role, DEFAULT_TIMEOUT_S)
        )
        self._api_key = api_key
        self._factory = chat_factory or default_chat_factory
        self._candidates = choice.candidates()
        self._index = 0
        self._chat = self._factory(api_key, self.choice)

    @property
    def choice(self) -> ModelChoice:
        return self._candidates[self._index]

    def fallback_ids(self) -> list[str]:
        return [c.model_id for c in self._candidates[self._index + 1 :]]

    def switch_model(self) -> bool:
        """Move to the next model in the role list. False when none is left."""
        if self._index + 1 >= len(self._candidates):
            return False
        old = self.choice.model_id
        self._index += 1
        self._chat = self._factory(self._api_key, self.choice)
        self.warn(f"[WARN] Switching model: {old} -> {self.choice.model_id}")
        return True

    def reset_model(self) -> None:
        """Go back to the first model of the role (the /new command)."""
        if self._index:
            self._index = 0
            self._chat = self._factory(self._api_key, self.choice)

    def invoke(self, messages: Sequence[BaseMessage], node: str) -> str:
        while True:
            self.tracker.check_budget()
            try:
                response = call_with_deadline(
                    functools.partial(self._chat.invoke, list(messages)),
                    self.timeout_s,
                    self.choice.model_id,
                )
            except Exception as exc:
                if isinstance(exc, ModelTimeoutError):
                    self.warn(f"[WARN] {exc}")
                if should_switch_model(exc) and self.switch_model():
                    continue
                raise
            self.tracker.add(self._record(response, node))
            content = response.content
            return content if isinstance(content, str) else str(content)

    def _record(self, response: Any, node: str) -> UsageRecord:
        usage = getattr(response, "usage_metadata", None) or {}
        raw = (getattr(response, "response_metadata", None) or {}).get(
            "token_usage"
        ) or {}
        prompt_tokens = int(usage.get("input_tokens") or raw.get("prompt_tokens") or 0)
        completion_tokens = int(
            usage.get("output_tokens") or raw.get("completion_tokens") or 0
        )
        reported = raw.get("cost")
        cost = (
            float(reported)
            if reported is not None
            else self.choice.price.cost(prompt_tokens, completion_tokens)
        )
        theoretical = self.choice.theoretical_price.cost(
            prompt_tokens, completion_tokens
        )
        return UsageRecord(
            node=node,
            model=self.choice.model_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            theoretical_cost_usd=max(theoretical, cost),
        )


KEY_REJECTED = (
    "OpenRouter rejected the API key (401) - check OPENROUTER_API_KEY in .env"
)


def verify_api_key(
    api_key: str, base_url: str = DEFAULT_BASE_URL, client: httpx.Client | None = None
) -> None:
    """Check the key once at startup with GET /key, so a wrong key fails before any task."""
    own_client = client is None
    client = client or httpx.Client(timeout=20)
    try:
        response = client.get(
            f"{base_url.rstrip('/')}/key",
            headers={"Authorization": f"Bearer {api_key}"},
        )
    except httpx.HTTPError as exc:
        raise ApiKeyError(
            "Cannot reach OpenRouter to check the API key - check your network connection"
        ) from exc
    finally:
        if own_client:
            client.close()
    if response.status_code in (401, 403):
        raise ApiKeyError(KEY_REJECTED)
    if response.status_code >= 400:
        raise ApiKeyError(
            f"OpenRouter returned HTTP {response.status_code} while checking the API key "
            "- try again later"
        )


def describe_error(exc: BaseException) -> str:
    """One-line '<what happened> - <what to do>' text for a failed LLM call."""
    if isinstance(exc, (BudgetExceededError, ApiKeyError)):
        return str(exc)
    if isinstance(exc, openai.AuthenticationError):
        return KEY_REJECTED
    if isinstance(exc, openai.RateLimitError):
        return "Rate limit reached (429) - wait a minute and try again"
    if isinstance(exc, openai.APIStatusError) and exc.status_code == 402:
        return "Not enough OpenRouter credit (402) - add credit or use PROFILE=free"
    if isinstance(exc, ModelTimeoutError):
        return (
            f"The model did not answer within {exc.seconds:g}s "
            "- try again, or wait a minute if the free models are busy"
        )
    if isinstance(exc, openai.APITimeoutError):
        return "The model did not answer in time - try again"
    if isinstance(exc, openai.APIConnectionError):
        return "Cannot reach OpenRouter - check your network connection"
    if isinstance(exc, openai.APIStatusError):
        return f"OpenRouter returned HTTP {exc.status_code} - try again later"
    return f"Model call failed ({type(exc).__name__}) - try again"
