"""Tests for the /summary command (bonus, docs/SPEC.md section 7). The LLM is mocked."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from agent import cli
from agent.llm import UsageRecord
from agent.tools import summary_path
from tests.conftest import FakeChat
from tests.test_cli import OUT_OF_SCOPE, _audit_app, _console, _page

NOW = datetime(2026, 11, 29, 21, 5, 9)
SUMMARY_FILE = "session-summary-20261129-210509.txt"


def _app_after_audit(make_llm, tmp_path: Path, answers: list[str]) -> tuple:
    page = _page(tmp_path)
    app, buffer, questions, _ = _audit_app(make_llm, answers)
    app.summary_dir = tmp_path
    app.handle(f"audit {page}")
    return app, buffer, questions


def test_summary_path_name(tmp_path: Path) -> None:
    assert summary_path(tmp_path, NOW) == tmp_path / SUMMARY_FILE


def test_summary_with_no_tasks_asks_nothing(make_llm, tmp_path: Path) -> None:
    console, buffer = _console()
    llm, tracker = make_llm(FakeChat())
    questions: list[str] = []
    app = cli.App(
        console, llm, tracker, read_answer=questions.append, summary_dir=tmp_path
    )
    assert app.handle("/summary") is True
    assert "nothing to summarize" in buffer.getvalue()
    assert questions == []
    assert list(tmp_path.iterdir()) == []


def test_summary_yes_saves_file(make_llm, tmp_path: Path) -> None:
    app, buffer, questions = _app_after_audit(make_llm, tmp_path, ["N", "Y"])
    assert app.summary(now=NOW) is True
    out = buffer.getvalue()
    assert "[INFO] Entering Node: confirm_summary" in out
    assert "[INFO] Entering Node: save_summary" in out
    assert questions[-1] == f"Save session summary to {tmp_path / SUMMARY_FILE}? [Y/N] "
    saved = (tmp_path / SUMMARY_FILE).read_text(encoding="utf-8")
    assert "LP Auditor Agent - session summary" in saved
    assert "Created: 2026-11-29 21:05:09" in saved
    assert "Tasks: 1 (audited 1, answered 0, refused 0, errors 0)" in saved
    assert "audited page_seo.html - Score 18/24 | Issues 6" in saved
    assert "Rule ids: SEO-01" in saved
    assert "Report: not saved" in saved
    assert "[COST]" in saved
    assert f"Session summary saved to {tmp_path / SUMMARY_FILE}" in out
    # confirm_summary runs again on resume; its lines are shown only once.
    assert out.count("Entering Node: confirm_summary") == 1


def test_summary_no_writes_nothing(make_llm, tmp_path: Path) -> None:
    app, buffer, _ = _app_after_audit(make_llm, tmp_path, ["N", "n"])
    app.summary(now=NOW)
    out = buffer.getvalue()
    assert "Session summary not saved." in out
    assert "save_summary" not in out
    assert not (tmp_path / SUMMARY_FILE).exists()


def test_summary_records_saved_report(make_llm, tmp_path: Path) -> None:
    app, _, _ = _app_after_audit(make_llm, tmp_path, ["Y", "Y"])
    app.summary(now=NOW)
    saved = (tmp_path / SUMMARY_FILE).read_text(encoding="utf-8")
    assert f"Report: saved to {tmp_path / 'page_seo.report.md'}" in saved


def test_summary_lists_refused_and_errors(make_llm, tmp_path: Path) -> None:
    console, _ = _console()
    llm, tracker = make_llm(FakeChat(content=OUT_OF_SCOPE))
    app = cli.App(
        console, llm, tracker, read_answer=lambda q: "Y", summary_dir=tmp_path
    )
    app.handle("What's the weather tomorrow?")
    app.tasks.append(
        cli.TaskRecord(request="audit x.html", outcome="error", error="boom")
    )
    app.summary(now=NOW)
    saved = (tmp_path / SUMMARY_FILE).read_text(encoding="utf-8")
    assert "Tasks: 2 (audited 0, answered 0, refused 1, errors 1)" in saved
    assert "Result: refused" in saved
    assert "Result: error - boom" in saved


def test_new_clears_tasks(make_llm, tmp_path: Path) -> None:
    app, buffer, _ = _app_after_audit(make_llm, tmp_path, ["N"])
    assert app.tasks
    app.handle("/new")
    assert app.tasks == []
    app.handle("/summary")
    assert "nothing to summarize" in buffer.getvalue()


def test_summary_write_error_is_one_line(make_llm, tmp_path: Path) -> None:
    app, buffer, _ = _app_after_audit(make_llm, tmp_path, ["N", "Y"])
    app.summary_dir = tmp_path / "missing-folder"
    assert app.summary(now=NOW) is False
    assert "[ERROR] Cannot write the session summary" in buffer.getvalue()


def test_session_summary_text_has_cost_table() -> None:
    record = UsageRecord("write_report", "m:free", 10, 5, 0.0, 0.001)
    task = cli.TaskRecord(
        request="audit a.html", outcome="audited", page_path="a.html", records=[record]
    )
    text = cli.session_summary([task], [record], "Profile: free", NOW)
    assert "Profile: free" in text
    assert "Session cost by node and model:" in text
    assert "write_report" in text
    assert "Issues 0 (high 0, medium 0, low 0)" in text
    assert "Rule ids:" not in text  # no findings, no id line


def test_help_lists_summary(make_llm) -> None:
    console, buffer = _console()
    llm, tracker = make_llm(FakeChat())
    cli.App(console, llm, tracker).handle("help")
    assert "/summary" in buffer.getvalue()
