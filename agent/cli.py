"""CLI entrypoint: `python -m agent.cli` or `agent.exe`."""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import re
import sys
import traceback
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from rich.console import Console
from rich.markdown import Markdown

from agent.graph import (
    INTERRUPT,
    RUN_NAME,
    SUMMARY_RUN_NAME,
    build_graph,
    build_summary_graph,
    configure_tracing,
    new_thread_id,
    resume_task,
    stream_summary,
    stream_task,
)
from agent.llm import (
    DEFAULT_MAX_COST_USD,
    ApiKeyError,
    CostTracker,
    OpenRouterLLM,
    UsageRecord,
    cost_line,
    cost_summary,
    describe_error,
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
from agent.nodes import SEVERITY_ORDER, StructuredOutputError, sort_findings
from agent.tools import score, summary_path

PROMPT = "lp-auditor> "
LOG_FILE = "agent.log"
COMMAND = re.compile(r"/[a-z]+")

HELP_TEXT = """\
LP Auditor Agent - audits a local landing-page HTML file for SEO, accessibility,
basic performance, i18n and link-safety issues, and writes a fix report.
You can also ask questions on those topics or on the last report of this session.

Commands:
  help, ?        Show this guide
  audit <path>   Audit a landing-page HTML file (or any message with a path)
  <question>     Ask about landing-page SEO, accessibility, performance, i18n,
                 link safety, or the last audit report
  /cost          Cost and tokens so far this session, by node and model
  /models        Active model per role
  /new           Clear the session (tasks, last report, cost records, first-choice models)
  /summary       Save a summary of this session to a .txt file (asks [Y/N] first)
  /quit          Exit

Audit examples:
  audit C:\\pages\\black-friday.html
  Check C:\\pages\\promo.html for accessibility problems

Question examples:
  why does alt text matter?
  what is a canonical link?
  how do I fix the first issue in the report?

Start options:
  --debug                      Show tracebacks and write them to agent.log
  --auto <path> --yes|--no     Run one audit without questions (Y/N answered by the flag)
"""

# Tracebacks go only to agent.log, and only with --debug; the logger is silent otherwise.
logger = logging.getLogger("lp_auditor")
logger.addHandler(logging.NullHandler())
logger.propagate = False


def _out(console: Console, text: str, style: str | None = None) -> None:
    """Print text literally: brackets like [COST] must not be read as rich markup."""
    console.print(text, style=style, markup=False, highlight=False, soft_wrap=True)


CODE_FENCE = re.compile(r"(^[ \t]*```.*?^[ \t]*```[ \t]*$)", re.MULTILINE | re.DOTALL)
CODE_SPAN = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)", re.DOTALL)


def keep_html_visible(text: str) -> str:
    """Backslash-escape `<` outside code, so raw tags are shown as text.

    rich drops raw HTML from Markdown, and reports and answers quote HTML all the
    time ("change <h1> to <h2>"): without this the fix itself would vanish.
    """
    parts = CODE_FENCE.split(text)
    for i in range(0, len(parts), 2):  # odd indexes are fenced code blocks
        pieces: list[str] = []
        pos = 0
        for span in CODE_SPAN.finditer(parts[i]):
            pieces.append(parts[i][pos : span.start()].replace("<", "\\<"))
            pieces.append(span.group(0))
            pos = span.end()
        pieces.append(parts[i][pos:].replace("<", "\\<"))
        parts[i] = "".join(pieces)
    return "".join(parts)


def _out_markdown(console: Console, text: str) -> None:
    """Render model-written Markdown (reports, answers) for the terminal.

    hyperlinks=False prints each link's real URL next to its text, so a link in
    model output cannot hide where it points. rich markup such as [red] stays literal.
    """
    console.print(Markdown(keep_html_visible(text), hyperlinks=False))


def error_line(console: Console, message: str) -> None:
    _out(console, f"[ERROR] {message}", style="red")


def error_message(exc: BaseException) -> str:
    """The one-line text for any failure; every error in the CLI goes through here."""
    if isinstance(
        exc,
        (
            StructuredOutputError,
            SettingsError,
            ModelConfigError,
            ModelsUnavailableError,
            ApiKeyError,
        ),
    ):
        return str(exc)
    return describe_error(exc)


def report_error(console: Console, exc: BaseException, debug: bool = False) -> None:
    """Central error handling: one [ERROR] line; the traceback only with --debug."""
    message = error_message(exc)
    error_line(console, message)
    if debug:
        logger.error(message, exc_info=exc)
        _out(console, "".join(traceback.format_exception(exc)).rstrip(), style="dim")


def app_dir() -> Path:
    """The folder of the exe, or the working directory when run from source."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def enable_debug_log(path: Path) -> None:
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)


def load_env() -> None:
    """Load .env next to the exe, or from the working directory / project root."""
    if getattr(sys, "frozen", False):
        candidates = [Path(sys.executable).resolve().parent / ".env"]
    else:
        candidates = [
            Path.cwd() / ".env",
            Path(__file__).resolve().parent.parent / ".env",
        ]
    for path in candidates:
        if path.is_file():
            load_dotenv(path, override=False)
            return


def get_api_key(prompt: Callable[[str], str] | None = getpass.getpass) -> str:
    """Key from the environment (.env); else a hidden prompt, when one is allowed."""
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key and prompt is not None:
        try:
            key = prompt("OpenRouter API key (input hidden): ").strip()
        except (EOFError, KeyboardInterrupt):
            key = ""
    return key


class SettingsError(ValueError):
    """A value in .env is invalid."""


def read_max_cost() -> float:
    raw = os.environ.get("MAX_COST_USD", "").strip()
    if not raw:
        return DEFAULT_MAX_COST_USD
    try:
        value = float(raw)
    except ValueError as exc:
        raise SettingsError(
            f"MAX_COST_USD is not a number: {raw!r} - fix it in .env"
        ) from exc
    if value <= 0:
        raise SettingsError("MAX_COST_USD must be greater than 0 - fix it in .env")
    return value


@dataclass
class TaskRecord:
    """What one task of the session did, for /summary."""

    request: str
    outcome: str
    page_path: str = ""
    findings: list[dict[str, Any]] = field(default_factory=list)
    saved_path: str = ""
    error: str = ""
    answer: str = ""
    records: list[UsageRecord] = field(default_factory=list)

    @classmethod
    def from_state(
        cls, request: str, state: dict[str, Any], records: Sequence[UsageRecord]
    ) -> TaskRecord:
        if state.get("error"):
            outcome = "error"
        elif state.get("in_scope") is False or state.get("injection_in_message"):
            outcome = "refused"
        elif state.get("answer"):
            outcome = "answered"
        else:
            outcome = "audited"
        return cls(
            request=request,
            outcome=outcome,
            page_path=state.get("page_path", ""),
            findings=list(state.get("findings", [])),
            saved_path=state.get("saved_path", ""),
            error=state.get("error", ""),
            answer=state.get("answer", ""),
            records=list(records),
        )


def _task_lines(number: int, task: TaskRecord) -> list[str]:
    lines = [f"{number}. {task.request}"]
    if task.outcome == "error":
        lines.append(f"   Result: error - {task.error}")
    elif task.outcome == "refused":
        lines.append("   Result: refused (out of scope or blocked)")
    elif task.outcome == "answered":
        lines.append("   Result: answered")
        lines.append("   Answer:")
        lines.extend(f"     {line}".rstrip() for line in task.answer.splitlines())
    else:
        passed, total = score(task.findings)
        counts = {
            s: sum(f["severity"] == s for f in task.findings) for s in SEVERITY_ORDER
        }
        lines.append(
            f"   Result: audited {Path(task.page_path).name} - Score {passed}/{total} "
            f"| Issues {len(task.findings)} (high {counts['high']}, "
            f"medium {counts['medium']}, low {counts['low']})"
        )
        if task.findings:
            ids = ", ".join(f["rule_id"] for f in sort_findings(task.findings))
            lines.append(f"   Rule ids: {ids}")
        report = f"saved to {task.saved_path}" if task.saved_path else "not saved"
        lines.append(f"   Report: {report}")
    lines.append(f"   {cost_line(task.records)}")
    return lines


def session_summary(
    tasks: Sequence[TaskRecord],
    records: Sequence[UsageRecord],
    models: str,
    now: datetime,
) -> str:
    """Plain-text session summary for /summary. Built in Python, no model call."""
    by_outcome = {
        o: sum(t.outcome == o for t in tasks)
        for o in ("audited", "answered", "refused")
    }
    errors = len(tasks) - sum(by_outcome.values())
    lines = [
        "LP Auditor Agent - session summary",
        f"Created: {now:%Y-%m-%d %H:%M:%S}",
        "",
        models,
        "",
        (
            f"Tasks: {len(tasks)} (audited {by_outcome['audited']}, "
            f"answered {by_outcome['answered']}, refused {by_outcome['refused']}, "
            f"errors {errors})"
        ),
        "",
    ]
    for number, task in enumerate(tasks, start=1):
        lines.extend(_task_lines(number, task))
        lines.append("")
    lines.append("Session cost by node and model:")
    lines.append(cost_summary(records))
    return "\n".join(lines) + "\n"


class App:
    """The REPL logic, independent of the input source so it can be tested."""

    def __init__(
        self,
        console: Console,
        llm: OpenRouterLLM,
        tracker: CostTracker,
        writer_llm: OpenRouterLLM | None = None,
        evaluator_llm: OpenRouterLLM | None = None,
        read_answer: Callable[[str], str] = input,
        profile: str = "free",
        judge_model: str = "",
        debug: bool = False,
        summary_dir: Path | None = None,
    ) -> None:
        self.console = console
        self.tasks: list[TaskRecord] = []
        # Short memory: only the last audit report, so questions can refer to it.
        self.last_report = ""
        self.summary_dir = summary_dir or app_dir()
        self.llm = llm
        self.writer_llm = writer_llm or llm
        self.evaluator_llm = evaluator_llm or llm
        self.tracker = tracker
        self.read_answer = read_answer
        self.profile = profile
        self.judge_model = judge_model
        self.debug = debug
        self._muted = False
        for role_llm in self._llms().values():
            # [WARN] lines are shown even while node lines are muted on resume.
            role_llm.warn = lambda text: _out(self.console, text, style="yellow")
        self.graph = build_graph(
            llm,
            printer=self._print,
            writer_llm=self.writer_llm,
            evaluator_llm=self.evaluator_llm,
            md_printer=self._print_markdown,
        )
        # The session summary stays plain text, on screen and in the saved file.
        self.summary_graph = build_summary_graph(printer=self._print)

    def _llms(self) -> dict[str, OpenRouterLLM]:
        return {
            "guard": self.llm,
            "writer": self.writer_llm,
            "evaluator": self.evaluator_llm,
        }

    def _print(self, text: str) -> None:
        if not self._muted:
            _out(self.console, text)

    def _print_markdown(self, text: str) -> None:
        if not self._muted:
            _out_markdown(self.console, text)

    def confirm(self, question: str) -> bool:
        """Ask a [Y/N] question until the answer is Y or N. End of input means No."""
        while True:
            try:
                answer = self.read_answer(f"{question} ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                return False
            if answer in ("y", "yes"):
                return True
            if answer in ("n", "no"):
                return False
            _out(self.console, "Please answer Y or N.")

    def handle(self, line: str) -> bool:
        """Handle one input line. Returns False when the session should end."""
        text = line.replace("﻿", "").strip()
        if not text:
            return True
        command = text.lower()
        if command in ("help", "?"):
            _out(self.console, HELP_TEXT)
        elif command == "/quit":
            _out(self.console, "Goodbye.")
            return False
        elif command == "/cost":
            _out(self.console, cost_summary(self.tracker.records), style="cyan")
        elif command == "/models":
            _out(self.console, self.models_text())
        elif command == "/new":
            self.new_session()
        elif command == "/summary":
            self.summary()
        elif COMMAND.fullmatch(command):
            error_line(
                self.console, f"Unknown command: {text} - type 'help' for the list"
            )
        else:
            self.ask(text)
        return True

    def models_text(self) -> str:
        lines = [f"Profile: {self.profile}"]
        for role, role_llm in self._llms().items():
            fallbacks = role_llm.fallback_ids()
            tail = f" (fallbacks: {', '.join(fallbacks)})" if fallbacks else ""
            lines.append(f"  {role:<10} {role_llm.choice.model_id}{tail}")
        if self.judge_model:
            lines.append(f"  {'judge':<10} {self.judge_model} (evals only)")
        return "\n".join(lines)

    def new_session(self) -> None:
        self.tracker.reset()
        self.tasks.clear()
        self.last_report = ""
        for role_llm in self._llms().values():
            role_llm.reset_model()
        _out(self.console, "Session cleared.")

    def _drive(
        self,
        graph: Any,
        events: Iterator[tuple[str, Any]],
        thread_id: str,
        run_name: str,
    ) -> dict[str, Any]:
        """Stream a graph to its end, asking [Y/N] at each interrupt(). Returns the
        merged state updates. Errors propagate to the caller."""
        state: dict[str, Any] = {}
        try:
            while True:
                question = ""
                for node, update in events:
                    if node == INTERRUPT:
                        question = update.get("question", "Continue? [Y/N]")
                        continue
                    self._muted = False
                    state.update(update)
                if not question:
                    return state
                approved = self.confirm(question)
                # On resume LangGraph runs the interrupted node again from its start;
                # its lines were already shown, so they stay quiet until it finishes.
                self._muted = True
                events = resume_task(graph, approved, thread_id, run_name)
        finally:
            self._muted = False

    def ask(self, message: str) -> bool:
        """Run one task through the graph, streaming node updates. True when no error."""
        self.tracker.start_task()
        state: dict[str, Any] = {}
        ok = False
        thread_id = new_thread_id()
        try:
            events = stream_task(self.graph, message, thread_id, self.last_report)
            state = self._drive(self.graph, events, thread_id, RUN_NAME)
        except Exception as exc:  # noqa: BLE001 - every failure becomes one clear line
            state["error"] = error_message(exc)
            report_error(self.console, exc, self.debug)
        else:
            if state.get("error"):
                error_line(self.console, state["error"])
            else:
                ok = True
                if state.get("report"):
                    self.last_report = state["report"]
                if state.get("answer"):
                    _out_markdown(self.console, state["reply"].strip())
                elif state.get("reply"):
                    _out(self.console, state["reply"].strip())
        records = self.tracker.task_records()
        self.tasks.append(TaskRecord.from_state(message, state, records))
        _out(self.console, cost_line(records), style="cyan")
        return ok

    def summary_text(self, now: datetime) -> str:
        return session_summary(
            self.tasks, self.tracker.records, self.models_text(), now
        )

    def summary(self, now: datetime | None = None) -> bool:
        """The /summary command: show the session summary, save it only after [Y/N]."""
        if not self.tasks:
            _out(self.console, "No tasks yet in this session - nothing to summarize.")
            return True
        now = now or datetime.now()
        path = str(summary_path(self.summary_dir, now))
        thread_id = new_thread_id()
        try:
            events = stream_summary(
                self.summary_graph, self.summary_text(now), path, thread_id
            )
            state = self._drive(self.summary_graph, events, thread_id, SUMMARY_RUN_NAME)
        except Exception as exc:  # noqa: BLE001 - every failure becomes one clear line
            report_error(self.console, exc, self.debug)
            return False
        if state.get("error"):
            error_line(self.console, state["error"])
            return False
        if state.get("reply"):
            _out(self.console, state["reply"])
        return True


def run_repl(app: App, read_line: Callable[[], str]) -> None:
    while True:
        try:
            line = read_line()
        except (EOFError, KeyboardInterrupt):
            _out(app.console, "Goodbye.")
            return
        if not app.handle(line):
            return


def run_auto(app: App, path: str, approve: bool) -> int:
    """One audit with no questions; the [Y/N] answer comes from --yes / --no."""
    answer = "Y" if approve else "N"

    def auto_answer(question: str) -> str:
        _out(app.console, f"{question}{answer} (--auto)")
        return answer

    app.read_answer = auto_answer
    return 0 if app.ask(f"audit {path}") else 1


def build_app(console: Console, debug: bool = False, interactive: bool = True) -> App:
    """Startup: env, model availability, key check. Raises SystemExit(1) on a clear error."""
    load_env()
    profile = os.environ.get("PROFILE", "").strip() or "free"
    try:
        max_cost = read_max_cost()
        config = load_config()
        base_url = config.get("base_url", DEFAULT_BASE_URL)
        available = fetch_available_models(base_url)
        choices = select_models(config, profile, available)

        if configure_tracing():
            _out(
                console,
                "[INFO] LangSmith tracing is on "
                f"(project: {os.environ['LANGSMITH_PROJECT']})",
            )
        else:
            _out(console, "[INFO] LangSmith tracing is off")

        api_key = get_api_key(getpass.getpass if interactive else None)
        if not api_key:
            raise ApiKeyError("No OpenRouter API key - add OPENROUTER_API_KEY to .env")
        verify_api_key(api_key, base_url)
    except Exception as exc:  # startup failures are one clear line
        report_error(console, exc, debug)
        raise SystemExit(1) from exc

    tracker = CostTracker(max_cost_usd=max_cost)
    guard, writer, evaluator = choices["guard"], choices["writer"], choices["evaluator"]
    llm = OpenRouterLLM(api_key, guard, tracker)
    writer_llm = OpenRouterLLM(api_key, writer, tracker)
    evaluator_llm = OpenRouterLLM(api_key, evaluator, tracker)
    _out(
        console,
        f"[INFO] Profile: {profile} | guard model: {guard.model_id} "
        f"| writer model: {writer.model_id} | evaluator model: {evaluator.model_id}",
    )
    return App(
        console,
        llm,
        tracker,
        writer_llm,
        evaluator_llm,
        profile=profile,
        judge_model=choices["judge"].model_id,
        debug=debug,
    )


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="agent",
        description="LP Auditor Agent - audits a landing-page HTML file.",
    )
    parser.add_argument(
        "--debug", action="store_true", help="show tracebacks and write agent.log"
    )
    parser.add_argument(
        "--auto", metavar="PATH", help="audit one file without questions"
    )
    answer = parser.add_mutually_exclusive_group()
    answer.add_argument("--yes", action="store_true", help="--auto: save the report")
    answer.add_argument("--no", action="store_true", help="--auto: do not save")
    args = parser.parse_args(argv)
    if args.auto and not (args.yes or args.no):
        parser.error("--auto needs --yes or --no")
    if (args.yes or args.no) and not args.auto:
        parser.error("--yes / --no only work with --auto <path>")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if not sys.stdin.isatty() and hasattr(sys.stdin, "reconfigure"):
        # Piped input (evals, PowerShell) is UTF-8 and may start with a BOM.
        sys.stdin.reconfigure(encoding="utf-8-sig", errors="replace")
    console = Console()
    if args.debug:
        log_path = app_dir() / LOG_FILE
        enable_debug_log(log_path)
        _out(console, f"[INFO] Debug mode: tracebacks are written to {log_path}")
    _out(
        console,
        "LP Auditor Agent - type 'help' for commands, '/quit' to exit.",
        style="bold",
    )
    try:
        try:
            app = build_app(console, debug=args.debug, interactive=not args.auto)
        except SystemExit as exc:
            return int(exc.code or 1)
        if args.auto:
            return run_auto(app, args.auto, approve=args.yes)
        read_line, app.read_answer = make_readers()
        run_repl(app, read_line)
        return 0
    except Exception as exc:  # noqa: BLE001 - last line of defence: never a raw crash
        report_error(console, exc, args.debug)
        return 1
    finally:
        flush_tracing()


def flush_tracing() -> None:
    """Send pending LangSmith traces before exit, so no thread dies at shutdown."""
    from langchain_core.tracers.langchain import wait_for_all_tracers

    wait_for_all_tracers()


def make_readers() -> tuple[Callable[[], str], Callable[[str], str]]:
    """(command reader, answer reader): prompt_toolkit in a terminal, input() when piped."""
    if not sys.stdin.isatty():
        return (lambda: input()), input

    from prompt_toolkit import PromptSession

    session: PromptSession[str] = PromptSession()
    answers: PromptSession[str] = PromptSession()
    return (lambda: session.prompt(PROMPT)), answers.prompt


if __name__ == "__main__":
    sys.exit(main())
