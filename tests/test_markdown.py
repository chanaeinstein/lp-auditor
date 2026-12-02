"""Tests for Markdown rendering of reports and answers in the CLI. No model calls."""

from __future__ import annotations

import io
from datetime import datetime

from rich.console import Console

from agent import cli
from tests.conftest import FakeChat

ANSWER_JSON = '{"intent": "question", "injection": false, "reason": "alt"}'


def _render(text: str) -> str:
    buffer = io.StringIO()
    cli._out_markdown(Console(file=buffer, force_terminal=False, width=120), text)
    return buffer.getvalue()


def test_bold_and_code_markers_are_not_shown() -> None:
    out = _render(
        "Use **one** H1, e.g. `<h1>Sale</h1>`.\n\n```html\n<title>Sale</title>\n```"
    )
    assert "**" not in out
    assert "`" not in out
    assert "one" in out
    assert "<h1>Sale</h1>" in out
    assert "<title>Sale</title>" in out


def test_raw_html_outside_code_stays_visible() -> None:
    # rich drops raw HTML; a fix like this would otherwise read "change Start to Start".
    out = _render(
        "Change <h1>Start</h1> to <h2>Start</h2>.\n\n<script>alert(1)</script>"
    )
    assert "<h1>Start</h1>" in out
    assert "<h2>Start</h2>" in out
    assert "<script>alert(1)</script>" in out


def test_link_shows_its_real_url() -> None:
    out = _render("[Sign in again](https://attacker.example/login)")
    assert "https://attacker.example/login" in out


def test_rich_markup_in_model_text_is_literal() -> None:
    assert "[red]x[/red]" in _render("[red]x[/red]")


def test_keep_html_visible_leaves_code_untouched() -> None:
    text = "a <b> `<i>` c\n```\n<p>x</p>\n```\n<u>"
    assert cli.keep_html_visible(text) == "a \\<b> `<i>` c\n```\n<p>x</p>\n```\n\\<u>"


def test_summary_file_keeps_raw_markdown(make_llm, tmp_path) -> None:
    buffer = io.StringIO()
    console = Console(file=buffer, force_terminal=False, width=200)
    answer = 'Use **alt** text: `<img alt="Sale">` (A11Y-02).'
    guard, tracker = make_llm(FakeChat(content=ANSWER_JSON))
    writer, _ = make_llm(FakeChat(content=answer), tracker)
    app = cli.App(
        console, guard, tracker, writer, read_answer=lambda q: "y", summary_dir=tmp_path
    )
    app.handle("why does alt text matter?")
    screen = buffer.getvalue()
    assert "**alt**" not in screen
    assert 'Use alt text: <img alt="Sale"> (A11Y-02).' in screen
    app.summary(now=datetime(2026, 12, 2, 12, 0, 0))
    saved = next(tmp_path.glob("session-summary-*.txt")).read_text(encoding="utf-8")
    assert answer in saved
