"""Tests for agent/cli.py. The LLM and the models endpoint are mocked."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from rich.console import Console

from agent import cli
from agent.llm import CostTracker
from agent.models import ModelsUnavailableError, Price
from tests.conftest import FakeChat


def _console() -> tuple[Console, io.StringIO]:
    buffer = io.StringIO()
    return Console(file=buffer, force_terminal=False, width=200), buffer


def _app(make_llm, chat: FakeChat) -> tuple[cli.App, io.StringIO]:
    console, buffer = _console()
    llm, tracker = make_llm(chat)
    return cli.App(console, llm, tracker), buffer


@pytest.mark.parametrize("command", ["help", "?", "  HELP  "])
def test_help_prints_guide(make_llm, command: str) -> None:
    chat = FakeChat()
    app, buffer = _app(make_llm, chat)
    assert app.handle(command) is True
    assert "/quit" in buffer.getvalue()
    assert "audit" in buffer.getvalue()
    assert chat.calls == []


def test_quit_ends_session(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat())
    assert app.handle("/quit") is False
    assert "Goodbye" in buffer.getvalue()


def test_empty_line_is_ignored(make_llm) -> None:
    chat = FakeChat()
    app, _ = _app(make_llm, chat)
    assert app.handle("   ") is True
    assert chat.calls == []


SEO_PAGE = (
    Path(__file__).resolve().parent.parent / "evals" / "fixtures" / "page_seo.html"
)
IN_SCOPE = '{"intent": "audit", "injection": false, "reason": "audit"}'
OUT_OF_SCOPE = '{"intent": "out_of_scope", "injection": false, "reason": "weather"}'


class ScriptedChat(FakeChat):
    def __init__(self, replies: list[str]) -> None:
        super().__init__()
        self.replies = list(replies)

    def invoke(self, messages):  # type: ignore[override]
        self.content = self.replies.pop(0)
        return super().invoke(messages)


CLEAN_PAGE = '{"injection": false, "quote": ""}'
WRITER = "## Summary\nSix.\n\n## Issues\n" + "\n".join(
    f"### [high] {i} - t"
    for i in ("SEO-01", "SEO-03", "SEO-05", "SEO-06", "SEO-07", "SEO-09")
)


def _audit_app(make_llm, answers: list[str]):
    console, buffer = _console()
    guard, tracker = make_llm(ScriptedChat([IN_SCOPE, CLEAN_PAGE]))
    writer_chat = FakeChat(content=WRITER)
    writer, _ = make_llm(writer_chat, tracker)
    evaluator, _ = make_llm(FakeChat(content='{"passed": true}'), tracker)
    questions: list[str] = []

    def read_answer(question: str) -> str:
        questions.append(question)
        return answers.pop(0)

    app = cli.App(console, guard, tracker, writer, evaluator, read_answer=read_answer)
    return app, buffer, questions, writer_chat


def _page(tmp_path: Path) -> Path:
    page = tmp_path / "page_seo.html"
    page.write_bytes(SEO_PAGE.read_bytes())
    return page


def test_audit_stops_at_yn_then_saves(make_llm, tmp_path) -> None:
    page = _page(tmp_path)
    app, buffer, questions, writer_chat = _audit_app(make_llm, ["maybe", "Y"])
    assert app.handle(f"audit {page}") is True
    out = buffer.getvalue()
    for node in (
        "input_guard",
        "load_page",
        "content_guard",
        "run_checks",
        "retrieve_rules",
        "write_report",
        "evaluator",
        "confirm_save",
        "save_report",
    ):
        assert out.count(f"[INFO] Entering Node: {node}") == 1
    # The report is rendered as Markdown: the heading shows without its "#".
    assert out.count("Landing Page Audit: page_seo.html") == 1
    assert "# Landing Page Audit" not in out
    assert "Score: 18/24 | Issues: 6 (high 1, medium 3, low 2)" in out
    saved = tmp_path / "page_seo.report.md"
    assert questions == [f"Save report to {saved}? [Y/N] "] * 2
    assert "Please answer Y or N." in out
    assert f"Report saved to {saved}" in out
    assert saved.read_text(encoding="utf-8").startswith("# Landing Page Audit")
    assert out.index("Report saved") < out.index("[COST] total $0.000000")
    assert "| calls 4" in out
    assert len(writer_chat.calls) == 1


def test_audit_answer_no_does_not_save(make_llm, tmp_path) -> None:
    page = _page(tmp_path)
    app, buffer, _, _ = _audit_app(make_llm, ["n"])
    app.handle(f"audit {page}")
    out = buffer.getvalue()
    assert "Report not saved." in out
    assert "save_report" not in out
    assert not (tmp_path / "page_seo.report.md").exists()


def test_end_of_input_at_question_means_no(make_llm, tmp_path) -> None:
    page = _page(tmp_path)
    app, buffer, _, _ = _audit_app(make_llm, [])  # pop from empty list -> IndexError

    def eof(_: str) -> str:
        raise EOFError

    app.read_answer = eof
    app.handle(f"audit {page}")
    assert "Report not saved." in buffer.getvalue()


def test_missing_file_prints_one_error_line(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat(content=IN_SCOPE))
    app.handle("audit no_such_page.html")
    out = buffer.getvalue()
    assert "[ERROR] File not found:" in out
    assert "check the path and try again" in out
    assert "run_checks" not in out


def test_out_of_scope_message_is_refused(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat(content=OUT_OF_SCOPE))
    app.handle("What's the weather?")
    out = buffer.getvalue()
    assert "[INFO] Entering Node: refuse" in out
    assert "I can only audit landing-page HTML files" in out


def test_model_error_prints_one_error_line(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat(error=RuntimeError("boom")))
    assert app.handle("hello") is True
    out = buffer.getvalue()
    assert "[ERROR] " in out
    assert "Traceback" not in out


def test_invalid_guard_json_prints_one_error_line(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat(content="not json"))
    app.handle("audit page.html")
    out = buffer.getvalue()
    assert "[ERROR] The input_guard model returned invalid JSON twice" in out
    assert "| calls 2" in out


def test_cost_line_is_per_task(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat(content=IN_SCOPE))
    app.handle("one")
    app.handle("two")
    assert buffer.getvalue().count("| calls 1") == 2


def test_run_repl_stops_on_quit_and_eof(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat())
    lines = iter(["help", "/quit", "never read"])
    cli.run_repl(app, lambda: next(lines))
    assert next(lines) == "never read"

    def eof() -> str:
        raise EOFError

    cli.run_repl(app, eof)
    assert buffer.getvalue().count("Goodbye") == 2


def test_get_api_key_prompts_when_missing(monkeypatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert cli.get_api_key(prompt=lambda _: " typed-key ") == "typed-key"


def test_read_max_cost(monkeypatch) -> None:
    monkeypatch.delenv("MAX_COST_USD", raising=False)
    assert cli.read_max_cost() == 0.50
    monkeypatch.setenv("MAX_COST_USD", "0.2")
    assert cli.read_max_cost() == 0.2
    monkeypatch.setenv("MAX_COST_USD", "abc")
    with pytest.raises(ValueError, match="MAX_COST_USD"):
        cli.read_max_cost()


def test_build_app_selects_guard_model(monkeypatch) -> None:
    config = cli.load_config()
    ids = {
        e["id"]
        for roles in config["profiles"].values()
        for es in roles.values()
        for e in es
    }
    monkeypatch.setattr(cli, "load_env", lambda: None)
    monkeypatch.setattr(
        cli, "fetch_available_models", lambda base_url: {i: Price() for i in ids}
    )
    checked: list[str] = []
    monkeypatch.setattr(
        cli, "verify_api_key", lambda key, base_url: checked.append(key)
    )
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("PROFILE", "free")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    console, buffer = _console()

    app = cli.build_app(console)

    free = config["profiles"]["free"]
    assert app.llm.choice.model_id == free["guard"][0]["id"]
    assert app.writer_llm.choice.model_id == free["writer"][0]["id"]
    assert app.evaluator_llm.choice.model_id == free["evaluator"][0]["id"]
    assert app.writer_llm.tracker is app.tracker
    assert isinstance(app.tracker, CostTracker)
    assert "[INFO] LangSmith tracing is off" in buffer.getvalue()
    assert checked == ["test-key"]
    assert app.profile == "free"
    assert app.judge_model == free["judge"][0]["id"]


def test_build_app_exits_cleanly_when_no_model(monkeypatch) -> None:
    def offline(base_url: str) -> dict:
        raise ModelsUnavailableError(
            "Cannot read the OpenRouter model list - check your network connection"
        )

    monkeypatch.setattr(cli, "load_env", lambda: None)
    monkeypatch.setattr(cli, "fetch_available_models", offline)
    console, buffer = _console()
    with pytest.raises(SystemExit):
        cli.build_app(console)
    assert buffer.getvalue().startswith("[ERROR] Cannot read the OpenRouter model list")


def test_byte_order_mark_is_ignored(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat())
    assert app.handle("﻿help") is True
    assert "/quit" in buffer.getvalue()


# --------------------------------------------------------------------------- day 6


def test_cost_command_shows_session_by_node_and_model(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat(content=IN_SCOPE))
    app.handle("one")
    app.handle("two")
    buffer.truncate(0)
    buffer.seek(0)
    assert app.handle("/cost") is True
    out = buffer.getvalue()
    assert "input_guard" in out
    assert "google/gemma-4-31b-it:free" in out
    assert "Session: [COST]" in out
    assert "calls 2" in out


def test_models_command_lists_roles(make_llm) -> None:
    console, buffer = _console()
    llm, tracker = make_llm(FakeChat())
    app = cli.App(console, llm, tracker, profile="free", judge_model="x/judge")
    app.handle("/models")
    out = buffer.getvalue()
    assert "Profile: free" in out
    for role in ("guard", "writer", "evaluator"):
        assert f"{role}" in out
    assert "google/gemma-4-31b-it:free" in out
    assert "x/judge (evals only)" in out


def test_new_command_clears_session(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat(content=IN_SCOPE))
    app.handle("one")
    assert app.tracker.records
    app.handle("/new")
    assert app.tracker.records == []
    assert "Session cleared." in buffer.getvalue()


def test_unknown_command_is_one_error_line(make_llm) -> None:
    chat = FakeChat()
    app, buffer = _app(make_llm, chat)
    app.handle("/frobnicate")
    assert "[ERROR] Unknown command: /frobnicate" in buffer.getvalue()
    assert chat.calls == []


def test_unix_style_path_is_not_a_command(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat(content=IN_SCOPE))
    app.handle("/tmp/page.html")
    out = buffer.getvalue()
    assert "Unknown command" not in out
    assert "[INFO] Entering Node: input_guard" in out


def test_wrong_key_at_startup_is_one_error_line(monkeypatch) -> None:
    monkeypatch.setattr(cli, "load_env", lambda: None)
    monkeypatch.setattr(
        cli, "fetch_available_models", lambda base_url: _all_available()
    )
    monkeypatch.setattr(cli, "verify_api_key", _reject_key)
    monkeypatch.setenv("OPENROUTER_API_KEY", "wrong-key")
    monkeypatch.setenv("PROFILE", "free")
    console, buffer = _console()
    with pytest.raises(SystemExit):
        cli.build_app(console)
    lines = [line for line in buffer.getvalue().splitlines() if "[ERROR]" in line]
    assert lines == [
        "[ERROR] OpenRouter rejected the API key (401) - check OPENROUTER_API_KEY in .env"
    ]
    assert "wrong-key" not in buffer.getvalue()
    assert "Traceback" not in buffer.getvalue()


def test_missing_key_in_auto_mode_does_not_prompt(monkeypatch) -> None:
    monkeypatch.setattr(cli, "load_env", lambda: None)
    monkeypatch.setattr(
        cli, "fetch_available_models", lambda base_url: _all_available()
    )
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    def no_prompt(_: str) -> str:
        raise AssertionError("must not prompt")

    monkeypatch.setattr(cli.getpass, "getpass", no_prompt)
    console, buffer = _console()
    with pytest.raises(SystemExit):
        cli.build_app(console, interactive=False)
    assert "[ERROR] No OpenRouter API key" in buffer.getvalue()


def test_get_api_key_end_of_input_means_no_key(monkeypatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    def eof(_: str) -> str:
        raise EOFError

    assert cli.get_api_key(prompt=eof) == ""


def test_debug_shows_traceback_and_writes_log(make_llm, tmp_path) -> None:
    log = tmp_path / "agent.log"
    cli.enable_debug_log(log)
    try:
        console, buffer = _console()
        llm, tracker = make_llm(FakeChat(error=RuntimeError("boom")))
        app = cli.App(console, llm, tracker, debug=True)
        app.handle("hello")
    finally:
        for handler in list(cli.logger.handlers):
            if isinstance(handler, cli.logging.FileHandler):
                handler.close()
                cli.logger.removeHandler(handler)
    out = buffer.getvalue()
    assert "[ERROR] Model call failed (RuntimeError) - try again" in out
    assert "Traceback" in out
    text = log.read_text(encoding="utf-8")
    assert "Traceback" in text
    assert "RuntimeError: boom" in text


def test_auto_yes_saves_without_asking(make_llm, tmp_path) -> None:
    page = _page(tmp_path)
    app, buffer, questions, _ = _audit_app(make_llm, [])
    assert cli.run_auto(app, str(page), approve=True) == 0
    saved = tmp_path / "page_seo.report.md"
    assert saved.is_file()
    assert questions == []
    assert f"Save report to {saved}? [Y/N] Y (--auto)" in buffer.getvalue()


def test_auto_no_does_not_save(make_llm, tmp_path) -> None:
    page = _page(tmp_path)
    app, buffer, _, _ = _audit_app(make_llm, [])
    assert cli.run_auto(app, str(page), approve=False) == 0
    assert not (tmp_path / "page_seo.report.md").exists()
    assert "Report not saved." in buffer.getvalue()


def test_auto_wrong_path_exits_1_with_one_error_line(make_llm) -> None:
    app, buffer = _app(make_llm, FakeChat(content=IN_SCOPE))
    assert cli.run_auto(app, "no_such_page.html", approve=True) == 1
    errors = [line for line in buffer.getvalue().splitlines() if "[ERROR]" in line]
    assert len(errors) == 1
    assert errors[0].startswith("[ERROR] File not found:")


@pytest.mark.parametrize(
    "argv",
    [["--auto", "x.html"], ["--yes"], ["--auto", "x.html", "--yes", "--no"]],
)
def test_parse_args_rejects_bad_combinations(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        cli.parse_args(argv)


def test_parse_args_auto() -> None:
    args = cli.parse_args(["--auto", "C:\\p\\a b.html", "--no", "--debug"])
    assert (args.auto, args.yes, args.no, args.debug) == (
        "C:\\p\\a b.html",
        False,
        True,
        True,
    )


def _all_available() -> dict[str, Price]:
    config = cli.load_config()
    return {
        e["id"]: Price()
        for roles in config["profiles"].values()
        for es in roles.values()
        for e in es
    }


def _reject_key(key: str, base_url: str) -> None:
    from agent.llm import KEY_REJECTED

    raise cli.ApiKeyError(KEY_REJECTED)
