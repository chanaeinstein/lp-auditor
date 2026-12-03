"""Desktop API session: runs the existing LangGraph workflow for the FastAPI sidecar.

Nothing here re-implements agent logic. A `Session` owns the same objects the CLI `App`
owns (role LLMs, cost tracker, audit graph, /summary graph, task history) and drives the
graph in a worker thread. Node lines printed by the graph become events that the API
streams as Server-Sent Events; an `interrupt()` becomes a pending question that the API
answers through a resume call.

One task is an audit or a question; the graph's `input_guard` decides which (and
`refuse` / `no_report` end it early). Like the CLI, the session keeps only the last
audit report as short memory and passes it to every task as `last_report`.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import openai

from agent.cli import (
    SettingsError,
    TaskRecord,
    app_dir,
    error_message,
    read_max_cost,
    session_summary,
)
from agent.graph import (
    INTERRUPT,
    RUN_NAME,
    SUMMARY_RUN_NAME,
    build_graph,
    build_summary_graph,
    new_thread_id,
    resume_task,
    stream_summary,
    stream_task,
)
from agent.llm import (
    ApiKeyError,
    BudgetExceededError,
    CostTracker,
    ModelTimeoutError,
    OpenRouterLLM,
    UsageRecord,
    cost_line,
    cost_summary,
    verify_api_key,
)
from agent.models import (
    DEFAULT_BASE_URL,
    ModelConfigError,
    ModelsUnavailableError,
    fetch_available_models,
    load_config,
    select_models,
)
from agent.nodes import StructuredOutputError
from agent.tools import (
    PageError,
    chunk_rule_ids,
    load_rules,
    save_report,
    score,
    summary_path,
)

logger = logging.getLogger("lp_auditor")

ENTERING = "[INFO] Entering Node: "
FINISHED = ("done", "error", "cancelled")


# --------------------------------------------------------------------------- errors


class ApiError(Exception):
    """An error the API returns as JSON: {"error": {"code", "message"}} with an HTTP status."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def payload(self) -> dict[str, Any]:
        return {"status": self.status, "code": self.code, "message": self.message}


NO_KEY_MESSAGE = (
    "No OpenRouter API key - add OPENROUTER_API_KEY to .env next to the app "
    "or enter the key in the app"
)

# The graph reports page problems as one-line strings in state["error"] (load_page).
STATE_ERRORS: tuple[tuple[str, int, str], ...] = (
    ("File not found", 404, "file_not_found"),
    ("Not an HTML file", 415, "not_html"),
    ("File too big", 413, "file_too_big"),
    ("No file path", 400, "no_path"),
    ("Cannot write", 500, "write_failed"),
)


def classify_state_error(text: str) -> ApiError:
    for prefix, status, code in STATE_ERRORS:
        if text.startswith(prefix):
            return ApiError(status, code, text)
    return ApiError(500, "task_failed", text)


def classify_error(exc: BaseException) -> ApiError:
    """Map every failure the CLI knows to an HTTP status. The message is the same curated
    one-line text the CLI prints (`cli.error_message`), never a raw exception string."""
    if isinstance(exc, ApiError):
        return exc
    if isinstance(exc, PageError):
        return classify_state_error(str(exc))
    message = error_message(exc)
    if isinstance(exc, ApiKeyError):
        if message.startswith("Cannot reach"):
            return ApiError(503, "network", message)
        if message.startswith("No OpenRouter API key"):
            return ApiError(401, "key_missing", NO_KEY_MESSAGE)
        if "rejected" in message:
            return ApiError(401, "key_invalid", message)
        return ApiError(502, "key_check_failed", message)
    if isinstance(exc, openai.AuthenticationError):
        return ApiError(401, "key_invalid", message)
    if isinstance(exc, openai.RateLimitError):
        return ApiError(429, "rate_limit", message)
    if isinstance(exc, openai.APIStatusError) and exc.status_code == 402:
        return ApiError(402, "no_credit", message)
    if isinstance(exc, (openai.APITimeoutError, ModelTimeoutError)):
        return ApiError(504, "timeout", message)
    if isinstance(exc, openai.APIConnectionError):
        return ApiError(503, "network", message)
    if isinstance(exc, openai.APIStatusError):
        return ApiError(502, "provider_error", message)
    if isinstance(exc, BudgetExceededError):
        return ApiError(409, "budget_exceeded", message)
    if isinstance(exc, ModelsUnavailableError):
        code = "network" if "network" in message else "models_unavailable"
        return ApiError(503, code, message)
    if isinstance(exc, StructuredOutputError):
        return ApiError(502, "bad_model_output", message)
    if isinstance(exc, (SettingsError, ModelConfigError)):
        return ApiError(500, "config", message)
    return ApiError(
        500, "internal", "Unexpected error - try again; details are in agent.log"
    )


# --------------------------------------------------------------------------- payloads


def cost_payload(records: Sequence[UsageRecord]) -> dict[str, Any]:
    """Cost and tokens grouped by node and model, plus totals and the CLI text lines."""
    groups: dict[tuple[str, str], list[UsageRecord]] = {}
    for record in records:
        groups.setdefault((record.node, record.model), []).append(record)
    rows = [
        {
            "node": node,
            "model": model,
            "calls": len(group),
            "tokens_in": sum(r.prompt_tokens for r in group),
            "tokens_out": sum(r.completion_tokens for r in group),
            "cost_usd": sum(r.cost_usd for r in group),
            "theoretical_cost_usd": sum(r.theoretical_cost_usd for r in group),
        }
        for (node, model), group in groups.items()
    ]
    return {
        "rows": rows,
        "total": {
            "calls": len(records),
            "tokens_in": sum(r.prompt_tokens for r in records),
            "tokens_out": sum(r.completion_tokens for r in records),
            "cost_usd": sum(r.cost_usd for r in records),
            "theoretical_cost_usd": sum(r.theoretical_cost_usd for r in records),
        },
        "line": cost_line(records),
        "table": cost_summary(records),
    }


CONTEXT_PREFIX = "Context: "
UNSAFE_NAME_CHARS = re.compile(r"[^\w\-. ()]", re.ASCII)


def split_context(reply: str) -> tuple[str, str]:
    """An answer reply is `<answer>\n\nContext: ...` (the line is computed in Python by
    `answer_question`). Returns (answer text, context line)."""
    text = (reply or "").strip()
    head, _, tail = text.rpartition("\n\n")
    if head and tail.startswith(CONTEXT_PREFIX) and "\n" not in tail:
        return head.strip(), tail
    return text, ""


SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}


def rule_field(text: str, name: str) -> str:
    """One `Name: value` line of a rules.md chunk (Why, Fix), or ""."""
    prefix = f"{name}:"
    for line in text.splitlines():
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return ""


def findings_payload(findings: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The structured findings of run_checks (and content_guard), high to low severity,
    each with its rule title, Why and Fix from rules.md. Plain Python, no model."""
    rules = load_rules()
    out = []
    for finding in sorted(findings, key=lambda f: SEVERITY_RANK.get(f["severity"], 3)):
        rule = rules.get(finding["rule_id"])
        out.append(
            {
                "rule_id": finding["rule_id"],
                "severity": finding["severity"],
                "element": finding.get("element", ""),
                "detail": finding.get("detail", ""),
                "title": rule.title if rule else "",
                "why": rule_field(rule.text, "Why") if rule else "",
                "fix": rule_field(rule.text, "Fix") if rule else "",
            }
        )
    return out


def score_payload(findings: Sequence[dict[str, Any]]) -> dict[str, int]:
    passed, total = score(list(findings))
    return {"passed": passed, "total": total}


def download_name(path: str, kind: str) -> str:
    """ASCII file name for the browser download: no folders, quotes or odd characters."""
    if kind == "summary":
        stem, suffix = Path(path).stem or "session-summary", ".txt"
    else:
        stem, suffix = Path(path).stem, ".report.md"
    stem = UNSAFE_NAME_CHARS.sub("_", stem).strip(" .") or "page"
    return stem[:80] + suffix


def remove_upload(folder: Path | None) -> None:
    """Delete the random temp folder of an uploaded page once its task is over. The
    folder name is generated by the server (uuid4), never taken from the request."""
    if folder is not None:
        shutil.rmtree(folder, ignore_errors=True)


# --------------------------------------------------------------------------- tasks


@dataclass
class Task:
    """One audit, question or /summary run. Its events are kept, so a late SSE client
    gets all of them. `kind` is "audit" for every graph task (audit or question)."""

    kind: str
    message: str
    # Set for an uploaded page: the random temp folder that holds the copy. The report
    # of such a task is never written to disk; the user downloads it after Save.
    upload_dir: Path | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    thread_id: str = field(default_factory=new_thread_id)
    status: str = "running"  # running | waiting | done | error | cancelled
    question: str = ""
    state: dict[str, Any] = field(default_factory=dict)
    error: ApiError | None = None
    cost: dict[str, Any] | None = None
    outcome: str = ""  # audited | answered | refused | error, set when the task ends
    nodes: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    _cond: threading.Condition = field(default_factory=threading.Condition, repr=False)

    def emit(self, kind: str, status: str | None = None, **data: Any) -> None:
        """Add an event. A status change is made in the same step, so a stream reader
        never sees the new status without the event that goes with it."""
        with self._cond:
            if status is not None:
                self.status = status
            event = {"type": kind, "seq": len(self.events), "ts": time.time(), **data}
            self.events.append(event)
            self._cond.notify_all()

    @property
    def finished(self) -> bool:
        return self.status in FINISHED

    def wait_events(
        self, start: int, timeout: float, stop_on_wait: bool = False
    ) -> tuple[list[dict[str, Any]], bool]:
        """Events from index `start` (waits up to `timeout` for new ones), and whether the
        stream is over: the task finished, or it waits for an answer and the client asked
        to stop there."""
        with self._cond:
            if len(self.events) <= start and not self._over(stop_on_wait):
                self._cond.wait(timeout)
            return self.events[start:], self._over(stop_on_wait)

    def _over(self, stop_on_wait: bool) -> bool:
        return self.finished or (stop_on_wait and self.status == "waiting")

    @property
    def downloadable(self) -> bool:
        """The user approved Save, so the text may leave the app as a download."""
        if not self.state.get("save_approved"):
            return False
        return bool(self.download()[1].strip())

    def download(self) -> tuple[str, str]:
        """(file name, text) of the report or summary. Served from memory, no file read."""
        if self.kind == "summary":
            path = self.state.get("summary_path", "")
            return download_name(path, "summary"), self.state.get("summary", "")
        path = self.state.get("page_path", "")
        return download_name(path, "audit"), self.state.get("report", "")

    def result(self) -> dict[str, Any]:
        state = self.state
        reply = (state.get("reply") or "").strip()
        answer, context = split_context(reply) if state.get("answer") else ("", "")
        downloadable = self.downloadable
        source = ""
        if state.get("page_path"):
            source = "upload" if self.upload_dir is not None else "path"
        return {
            "id": self.id,
            "kind": self.kind,
            "message": self.message,
            "status": self.status,
            "intent": state.get("intent", ""),
            "outcome": self.outcome,
            "nodes": list(self.nodes),
            "source": source,
            "question": self.question if self.status == "waiting" else "",
            "report": state.get("report", ""),
            "summary": state.get("summary", ""),
            "reply": reply,
            "answer": answer,
            "context": context,
            "page_path": state.get("page_path", ""),
            "saved_path": state.get("saved_path", ""),
            "download_url": f"/api/tasks/{self.id}/download" if downloadable else "",
            "download_name": self.download()[0] if downloadable else "",
            "findings": findings_payload(state.get("findings", [])),
            "score": score_payload(state["findings"]) if "findings" in state else None,
            "retrieved_rules": chunk_rule_ids(state.get("rules", [])),
            "in_scope": state.get("in_scope"),
            "injection_in_message": bool(state.get("injection_in_message")),
            "injection_in_page": bool(state.get("injection_in_page")),
            "eval_passed": state.get("eval_passed"),
            "error": self.error.payload() if self.error else None,
            "cost": self.cost,
        }


class Session:
    """The API twin of `cli.App`: same graph, same tracker, same task history."""

    def __init__(
        self,
        llm: OpenRouterLLM,
        tracker: CostTracker,
        writer_llm: OpenRouterLLM | None = None,
        evaluator_llm: OpenRouterLLM | None = None,
        profile: str = "free",
        judge_model: str = "",
        summary_dir: Path | None = None,
    ) -> None:
        self.llms = {
            "guard": llm,
            "writer": writer_llm or llm,
            "evaluator": evaluator_llm or llm,
        }
        self.tracker = tracker
        self.profile = profile
        self.judge_model = judge_model
        self.summary_dir = summary_dir or app_dir()
        self.history: list[TaskRecord] = []
        # Short memory, same as the CLI: only the last audit report of the session.
        self.last_report = ""
        self.tasks: dict[str, Task] = {}
        self._active: Task | None = None
        self._lock = threading.Lock()
        self._muted = False
        for role_llm in self.llms.values():
            role_llm.warn = self._warn
        self.graph = build_graph(
            llm,
            printer=self._print,
            writer_llm=self.llms["writer"],
            evaluator_llm=self.llms["evaluator"],
            report_saver=self._save_report,
        )
        self.summary_graph = build_summary_graph(printer=self._print)

    # ---------------------------------------------------------------- graph output

    def _print(self, text: str) -> None:
        task = self._active
        if task is None or self._muted:
            return
        if text.startswith(ENTERING):
            node = text[len(ENTERING) :].strip()
            task.nodes.append(node)
            task.emit("node", node=node, line=text)
        else:
            task.emit("log", text=text)

    def _save_report(self, page_path: str, report: str) -> Path | None:
        """The graph's save_report node calls this, only after the user approved Save.
        A local page gets `<page>.report.md` next to it, like the CLI. An uploaded page
        lives in a temp folder, so its report is handed over as a download instead."""
        task = self._active
        if task is not None and task.upload_dir is not None:
            return None
        return save_report(page_path, report)

    def _warn(self, text: str) -> None:
        if self._active is not None:
            self._active.emit("warn", text=text)

    # ---------------------------------------------------------------- tasks

    def get_task(self, task_id: str) -> Task:
        task = self.tasks.get(task_id)
        if task is None:
            raise ApiError(404, "task_not_found", "Unknown task id - start a new audit")
        return task

    def _claim(self, task: Task) -> None:
        with self._lock:
            active = self._active
            if active is not None and not active.finished:
                if active.status == "waiting":
                    raise ApiError(
                        409,
                        "waiting_for_answer",
                        "A task is waiting for your Save / Don't save answer - answer it first",
                    )
                raise ApiError(
                    409, "busy", "A task is still running - wait until it ends"
                )
            self._active = task
            self.tasks[task.id] = task

    def start_audit(self, message: str, upload_dir: Path | None = None) -> Task:
        """Start one graph task: an audit or a question (input_guard decides)."""
        task = Task(kind="audit", message=message, upload_dir=upload_dir)
        try:
            self._claim(task)
        except ApiError:
            remove_upload(upload_dir)
            raise
        self.tracker.start_task()
        events = stream_task(self.graph, message, task.thread_id, self.last_report)
        self._spawn(task, events)
        return task

    def summary_text(self, now: datetime) -> str:
        return session_summary(
            self.history, self.tracker.records, self.models_text(), now
        )

    def start_summary(self, now: datetime | None = None) -> Task:
        if not self.history:
            raise ApiError(
                409, "no_tasks", "No tasks yet in this session - nothing to summarize"
            )
        now = now or datetime.now()
        self.summary_dir.mkdir(parents=True, exist_ok=True)
        path = str(summary_path(self.summary_dir, now))
        text = self.summary_text(now)
        task = Task(
            kind="summary",
            message="/summary",
            state={"summary": text, "summary_path": path},
        )
        self._claim(task)
        events = stream_summary(self.summary_graph, text, path, task.thread_id)
        self._spawn(task, events)
        return task

    def resume(self, task_id: str, approve: bool) -> Task:
        task = self.get_task(task_id)
        with self._lock:
            if task.status != "waiting":
                raise ApiError(
                    409, "not_waiting", "This task is not waiting for an answer"
                )
            task.status = "running"
        task.emit("answer", approved=approve)
        graph, run_name = (
            (self.graph, RUN_NAME)
            if task.kind == "audit"
            else (self.summary_graph, SUMMARY_RUN_NAME)
        )
        # LangGraph runs the interrupted node again from its start on resume; its lines
        # were already sent, so they stay quiet until it finishes (same as the CLI).
        self._muted = True
        self._spawn(task, resume_task(graph, approve, task.thread_id, run_name))
        return task

    def _spawn(self, task: Task, events: Iterator[tuple[str, Any]]) -> None:
        thread = threading.Thread(
            target=self._run,
            args=(task, events),
            name=f"task-{task.id[:8]}",
            daemon=True,
        )
        thread.start()

    def _run(self, task: Task, events: Iterator[tuple[str, Any]]) -> None:
        try:
            for node, update in events:
                if node == INTERRUPT:
                    task.question = update.get("question", "Continue? [Y/N]")
                    if task.upload_dir is not None:
                        name = download_name(task.state.get("page_path", ""), "audit")
                        task.question = f"Save the report as {name} (download)? [Y/N]"
                    self._muted = False
                    task.emit(
                        "interrupt",
                        status="waiting",
                        question=task.question,
                        report=task.state.get("report", ""),
                        summary=task.state.get("summary", ""),
                    )
                    return
                self._muted = False
                task.state.update(update)
                task.emit("node_done", node=node)
                if node == "run_checks":
                    # The structured findings exist from here on, before the report is
                    # written and before the save question: the UI builds its card now.
                    findings = update.get("findings", [])
                    task.emit(
                        "findings",
                        findings=findings_payload(findings),
                        score=score_payload(findings),
                    )
                if "rules" in update:
                    # The RAG step is done: the UI shows the retrieved rules now, not
                    # only when the task ends (an audit ends after the Save answer).
                    task.emit("rules", ids=chunk_rule_ids(update["rules"]))
                if "report" in update:
                    task.emit("report", markdown=update["report"])
        except Exception as exc:  # every failure becomes one JSON error
            logger.error("Task %s failed", task.id, exc_info=exc)
            self._finish(task, classify_error(exc))
        else:
            error = task.state.get("error")
            self._finish(task, classify_state_error(error) if error else None)
        finally:
            self._muted = False

    def _finish(self, task: Task, error: ApiError | None) -> None:
        if task.kind == "audit":
            records = self.tracker.task_records()
            state = dict(task.state)
            if error is not None:
                state["error"] = error.message
            record = TaskRecord.from_state(task.message, state, records)
            self.history.append(record)
            task.outcome = record.outcome
            task.cost = cost_payload(records)
            # Same rule as the CLI: a finished audit's report becomes the short memory,
            # saved or not, so the next question can refer to it.
            if error is None and state.get("report"):
                self.last_report = state["report"]
            remove_upload(task.upload_dir)
        task.error = error
        final = "error" if error else "done"
        if error is not None:
            task.emit("error", error=error.payload())
        result = {**task.result(), "status": final}
        task.emit("done", status=final, result=result)
        with self._lock:
            if self._active is task:
                self._active = None

    # ---------------------------------------------------------------- session info

    def models_payload(self) -> dict[str, Any]:
        roles = [
            {
                "role": role,
                "model": role_llm.choice.model_id,
                "fallbacks": role_llm.fallback_ids(),
            }
            for role, role_llm in self.llms.items()
        ]
        return {
            "profile": self.profile,
            "roles": roles,
            "judge": self.judge_model,
            "text": self.models_text(),
        }

    def models_text(self) -> str:
        lines = [f"Profile: {self.profile}"]
        for role, role_llm in self.llms.items():
            fallbacks = role_llm.fallback_ids()
            tail = f" (fallbacks: {', '.join(fallbacks)})" if fallbacks else ""
            lines.append(f"  {role:<10} {role_llm.choice.model_id}{tail}")
        if self.judge_model:
            lines.append(f"  {'judge':<10} {self.judge_model} (evals only)")
        return "\n".join(lines)

    def cost(self) -> dict[str, Any]:
        return cost_payload(self.tracker.records)

    def new_session(self) -> None:
        """The /new command. A task that waits for an answer is dropped (nothing saved)."""
        with self._lock:
            active = self._active
            if active is not None and active.status == "running":
                raise ApiError(
                    409, "busy", "A task is still running - wait until it ends"
                )
            self._active = None
        if active is not None and active.status == "waiting":
            remove_upload(active.upload_dir)
            active.emit(
                "done",
                status="cancelled",
                result={**active.result(), "status": "cancelled"},
            )
        self.tracker.reset()
        self.last_report = ""
        self.history.clear()
        self.tasks.clear()
        for role_llm in self.llms.values():
            role_llm.reset_model()


# --------------------------------------------------------------------------- backend


SessionFactory = Callable[[str], Session]


def build_live_session(api_key: str) -> Session:
    """Startup work of `cli.build_app`, minus the console: config, models, LLM clients."""
    profile = os.environ.get("PROFILE", "").strip() or "free"
    max_cost = read_max_cost()
    config = load_config()
    base_url = config.get("base_url", DEFAULT_BASE_URL)
    choices = select_models(config, profile, fetch_available_models(base_url))
    # Same startup check as the CLI: a wrong key fails before any task.
    verify_api_key(api_key, base_url)
    tracker = CostTracker(max_cost_usd=max_cost)
    return Session(
        OpenRouterLLM(api_key, choices["guard"], tracker),
        tracker,
        OpenRouterLLM(api_key, choices["writer"], tracker),
        OpenRouterLLM(api_key, choices["evaluator"], tracker),
        profile=profile,
        judge_model=choices["judge"].model_id,
        summary_dir=default_summary_dir(),
    )


def default_summary_dir() -> Path:
    """Where the desktop app writes /summary files: LP_SUMMARY_DIR, or Documents\\LP
    Auditor. Never the repository or the install folder (often read-only)."""
    configured = os.environ.get("LP_SUMMARY_DIR", "").strip()
    return Path(configured) if configured else Path.home() / "Documents" / "LP Auditor"


def check_key(api_key: str) -> None:
    verify_api_key(api_key, load_config().get("base_url", DEFAULT_BASE_URL))


KEY_SHAPE = re.compile(r"[A-Za-z0-9_\-]{10,200}")


class Backend:
    """Process-wide state of the sidecar: the API key (memory only) and the session."""

    def __init__(
        self,
        api_key: str = "",
        key_source: str = "",
        session_factory: SessionFactory = build_live_session,
        key_checker: Callable[[str], None] = check_key,
    ) -> None:
        self._api_key = api_key.strip()
        self.key_source = key_source if self._api_key else ""
        self._factory = session_factory
        self._check_key = key_checker
        self._session: Session | None = None
        self._lock = threading.Lock()

    @property
    def has_key(self) -> bool:
        return bool(self._api_key)

    @property
    def ready(self) -> bool:
        return self._session is not None

    def session(self) -> Session:
        with self._lock:
            if self._session is None:
                if not self._api_key:
                    raise ApiError(401, "key_missing", NO_KEY_MESSAGE)
                self._session = self._factory(self._api_key)
            return self._session

    def peek_session(self) -> Session | None:
        return self._session

    def set_key(self, api_key: str) -> None:
        """Check the key with OpenRouter, keep it in memory only, start a fresh session."""
        key = api_key.strip()
        if not KEY_SHAPE.fullmatch(key):
            raise ApiError(
                400, "key_format", "That does not look like an OpenRouter API key"
            )
        self._check_key(key)
        with self._lock:
            active = self._session._active if self._session else None
            if active is not None and active.status == "running":
                raise ApiError(
                    409, "busy", "A task is still running - wait until it ends"
                )
            self._api_key = key
            self.key_source = "app"
            self._session = None
