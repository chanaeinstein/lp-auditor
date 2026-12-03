"""Tests for the desktop API (agent/api.py, agent/api_session.py).

FastAPI TestClient against the real graph; every LLM is a fake, no network is used.
"""

from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from agent import api, api_session
from agent.api_session import (
    ApiError,
    Backend,
    Session,
    classify_error,
    classify_state_error,
    download_name,
    split_context,
)
from agent.llm import (
    KEY_REJECTED,
    ApiKeyError,
    BudgetExceededError,
    ModelTimeoutError,
)
from agent.models import ModelsUnavailableError
from agent.nodes import NO_AUDIT_TEXT
from tests.conftest import FakeChat

FIXTURES = Path(__file__).resolve().parent.parent / "evals" / "fixtures"
SEO_PAGE = FIXTURES / "page_seo.html"
IN_SCOPE = '{"intent": "audit", "injection": false, "reason": "audit"}'
QUESTION = '{"intent": "question", "injection": false, "reason": "question"}'
OUT_OF_SCOPE = '{"intent": "out_of_scope", "injection": false, "reason": "weather"}'
ANSWER = "Give every image an `alt` text (A11Y-01)."
CLEAN_PAGE = '{"injection": false, "quote": ""}'
WRITER = "## Summary\nSix.\n\n## Issues\n" + "\n".join(
    f"### [high] {i} - t"
    for i in ("SEO-01", "SEO-03", "SEO-05", "SEO-06", "SEO-07", "SEO-09")
)
HEADERS = {api.CLIENT_HEADER: "1"}
AUDIT_NODES = [
    "input_guard",
    "load_page",
    "content_guard",
    "run_checks",
    "retrieve_rules",
    "write_report",
    "evaluator",
    "confirm_save",
]


class ScriptedChat(FakeChat):
    """Returns the given replies in order, then repeats the last one."""

    def __init__(self, replies: list[str]) -> None:
        super().__init__()
        self.replies = list(replies)

    def invoke(self, messages):  # type: ignore[override]
        if len(self.replies) > 1:
            self.content = self.replies.pop(0)
        else:
            self.content = self.replies[0]
        return super().invoke(messages)


GuardFactory = Callable[[], FakeChat]


@pytest.fixture
def make_client(make_llm, tmp_path, monkeypatch):
    """A TestClient over a Backend whose sessions use fake LLMs."""
    monkeypatch.setenv("LP_UPLOAD_DIR", str(tmp_path / "uploads"))

    def _make(
        guard: GuardFactory | None = None,
        api_key: str = "sk-or-test-key-123",
        key_checker: Callable[[str], None] = lambda key: None,
        writer_chat: GuardFactory | None = None,
    ) -> tuple[TestClient, Backend]:
        def factory(key: str) -> Session:
            guard_chat = guard() if guard else ScriptedChat([IN_SCOPE, CLEAN_PAGE])
            llm, tracker = make_llm(guard_chat)
            chat = writer_chat() if writer_chat else FakeChat(content=WRITER)
            writer, _ = make_llm(chat, tracker)
            evaluator, _ = make_llm(FakeChat(content='{"passed": true}'), tracker)
            return Session(
                llm, tracker, writer, evaluator, summary_dir=tmp_path / "summaries"
            )

        backend = Backend(
            api_key=api_key,
            key_source="env",
            session_factory=factory,
            key_checker=key_checker,
        )
        (tmp_path / "summaries").mkdir(exist_ok=True)
        return TestClient(api.create_app(backend, keepalive=0.05)), backend

    return _make


def _page(tmp_path: Path, name: str = "page_seo.html") -> Path:
    page = tmp_path / name
    page.write_bytes(SEO_PAGE.read_bytes())
    return page


def _wait(client: TestClient, task_id: str, timeout: float = 10) -> dict[str, Any]:
    """Poll the task until it waits for an answer or ends."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = client.get(f"/api/tasks/{task_id}").json()
        if result["status"] != "running":
            return result
        time.sleep(0.02)
    raise AssertionError("task did not stop in time")


def _events(
    client: TestClient, task_id: str, stop_on_wait: bool = False, **headers: str
) -> list[dict[str, Any]]:
    url = f"/api/tasks/{task_id}/events"
    params = {"stop_on_wait": "true"} if stop_on_wait else {}
    events: list[dict[str, Any]] = []
    with client.stream("GET", url, params=params, headers=headers) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: ") :]))
    return events


def _start(client: TestClient, **body: str) -> str:
    response = client.post("/api/audit", json=body, headers=HEADERS)
    assert response.status_code == 202, response.text
    return response.json()["task_id"]


# --------------------------------------------------------------------------- basics


def test_health_reports_key_and_never_the_key_itself(make_client) -> None:
    client, _ = make_client()
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["key_configured"] is True
    assert body["key_source"] == "env"
    assert "sk-or-test-key-123" not in json.dumps(body)


def test_health_without_key(make_client) -> None:
    client, _ = make_client(api_key="")
    body = client.get("/api/health").json()
    assert body["key_configured"] is False
    assert body["key_source"] == ""


def test_post_without_client_header_is_rejected(make_client) -> None:
    client, _ = make_client()
    response = client.post("/api/audit", json={"message": "audit x.html"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "client_header"


def test_cors_allows_only_known_origins(make_client) -> None:
    client, _ = make_client()
    preflight = {
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": api.CLIENT_HEADER,
    }
    ok = client.options(
        "/api/audit", headers={"Origin": "http://localhost:5173", **preflight}
    )
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.options(
        "/api/audit", headers={"Origin": "https://evil.example", **preflight}
    )
    assert "access-control-allow-origin" not in bad.headers


def test_help_returns_cli_guide(make_client) -> None:
    client, _ = make_client()
    assert "/summary" in client.get("/api/help").json()["text"]


def test_audit_without_key_is_401(make_client) -> None:
    client, _ = make_client(api_key="")
    response = client.post(
        "/api/audit", json={"message": "audit a.html"}, headers=HEADERS
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "key_missing"


def test_empty_message_is_400(make_client) -> None:
    client, _ = make_client()
    response = client.post("/api/audit", json={"message": "  "}, headers=HEADERS)
    assert response.status_code == 400


def test_too_long_message_is_422(make_client) -> None:
    client, _ = make_client()
    response = client.post(
        "/api/audit", json={"message": "a" * (api.MESSAGE_MAX + 1)}, headers=HEADERS
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_unknown_task_is_404(make_client) -> None:
    client, _ = make_client()
    client.get("/api/models")  # start the session
    response = client.get("/api/tasks/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "task_not_found"


# --------------------------------------------------------------------------- API key


def test_set_key_keeps_it_in_memory(make_client) -> None:
    checked: list[str] = []
    client, backend = make_client(api_key="", key_checker=checked.append)
    response = client.post(
        "/api/key", json={"api_key": "sk-or-v1-abcdef123456"}, headers=HEADERS
    )
    assert response.status_code == 200
    assert "sk-or" not in response.text
    assert checked == ["sk-or-v1-abcdef123456"]
    assert client.get("/api/health").json()["key_source"] == "app"
    assert backend.has_key


def test_rejected_key_is_401(make_client) -> None:
    def reject(_: str) -> None:
        raise ApiKeyError(KEY_REJECTED)

    client, backend = make_client(api_key="", key_checker=reject)
    response = client.post(
        "/api/key", json={"api_key": "sk-or-v1-wrongwrong"}, headers=HEADERS
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "key_invalid"
    assert not backend.has_key


def test_badly_shaped_key_is_400(make_client) -> None:
    client, _ = make_client(api_key="")
    response = client.post("/api/key", json={"api_key": "a b"}, headers=HEADERS)
    assert response.status_code == 400


# --------------------------------------------------------------------------- audits


def test_audit_streams_nodes_waits_then_saves(make_client, tmp_path) -> None:
    client, _ = make_client()
    page = _page(tmp_path)
    task_id = _start(client, message=f"audit {page}")

    waiting = _wait(client, task_id)
    assert waiting["status"] == "waiting"
    saved = tmp_path / "page_seo.report.md"
    assert waiting["question"] == f"Save report to {saved}? [Y/N]"
    assert waiting["report"].startswith("# Landing Page Audit: page_seo.html")
    assert not saved.exists()  # nothing is written before the answer

    first = _events(client, task_id, stop_on_wait=True)
    entered = [e["node"] for e in first if e["type"] == "node"]
    assert entered == AUDIT_NODES
    assert all(
        e["line"] == f"[INFO] Entering Node: {e['node']}"
        for e in first
        if e["type"] == "node"
    )
    assert first[-1]["type"] == "interrupt"
    assert "Score: 18/24" in first[-1]["report"]

    response = client.post(
        f"/api/tasks/{task_id}/resume", json={"approve": True}, headers=HEADERS
    )
    assert response.status_code == 200
    events = _events(client, task_id)
    after = events[len(first) :]
    assert [e["node"] for e in after if e["type"] == "node"] == ["save_report"]
    assert after[0]["type"] == "answer"
    assert after[0]["seq"] == len(first)
    assert after[0]["approved"] is True
    assert all(isinstance(e["ts"], float) for e in events)
    done = events[-1]
    assert done["type"] == "done"
    result = done["result"]
    assert result["status"] == "done"
    assert result["saved_path"] == str(saved)
    assert result["reply"] == f"Report saved to {saved}"
    assert saved.read_text(encoding="utf-8").startswith("# Landing Page Audit")
    assert result["cost"]["total"]["calls"] == 4
    assert {r["node"] for r in result["cost"]["rows"]} == {
        "input_guard",
        "content_guard",
        "write_report",
        "evaluator",
    }
    assert "SEO-01" in result["retrieved_rules"]
    assert len(result["findings"]) == 6
    assert result["intent"] == "audit"
    assert result["outcome"] == "audited"
    assert result["source"] == "path"
    assert result["download_url"] == f"/api/tasks/{task_id}/download"
    assert result["download_name"] == "page_seo.report.md"
    rules = [e for e in first if e["type"] == "rules"]
    assert len(rules) == 1 and rules[0]["ids"] == result["retrieved_rules"]


def test_reject_does_not_save(make_client, tmp_path) -> None:
    client, _ = make_client()
    page = _page(tmp_path)
    task_id = _start(client, path=str(page))
    assert _wait(client, task_id)["status"] == "waiting"
    client.post(
        f"/api/tasks/{task_id}/resume", json={"approve": False}, headers=HEADERS
    )
    result = _events(client, task_id)[-1]["result"]
    assert result["reply"] == "Report not saved."
    assert result["saved_path"] == ""
    assert not (tmp_path / "page_seo.report.md").exists()


def test_resume_twice_is_409(make_client, tmp_path) -> None:
    client, _ = make_client()
    task_id = _start(client, path=str(_page(tmp_path)))
    _wait(client, task_id)
    client.post(
        f"/api/tasks/{task_id}/resume", json={"approve": False}, headers=HEADERS
    )
    _events(client, task_id)
    again = client.post(
        f"/api/tasks/{task_id}/resume", json={"approve": True}, headers=HEADERS
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "not_waiting"


def test_new_audit_while_waiting_is_409(make_client, tmp_path) -> None:
    client, _ = make_client()
    task_id = _start(client, path=str(_page(tmp_path)))
    _wait(client, task_id)
    response = client.post(
        "/api/audit", json={"message": "audit b.html"}, headers=HEADERS
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "waiting_for_answer"


def test_last_event_id_replays_only_newer_events(make_client, tmp_path) -> None:
    client, _ = make_client()
    task_id = _start(client, path=str(_page(tmp_path)))
    _wait(client, task_id)
    events = _events(client, task_id, stop_on_wait=True, **{"Last-Event-ID": "5"})
    assert events[0]["seq"] == 6


def test_out_of_scope_is_refused(make_client) -> None:
    client, _ = make_client(guard=lambda: FakeChat(content=OUT_OF_SCOPE))
    task_id = _start(client, message="What's the weather?")
    result = _wait(client, task_id)
    assert result["status"] == "done"
    assert result["in_scope"] is False
    assert result["reply"].startswith("I can only audit landing-page HTML files")


@pytest.mark.parametrize(
    ("name", "content", "status", "code"),
    [
        ("missing.html", None, 404, "file_not_found"),
        ("notes.txt", b"hello", 415, "not_html"),
        ("huge.html", b"<p>" + b"a" * (2 * 1024 * 1024), 413, "file_too_big"),
    ],
)
def test_bad_path_fails_at_once_without_model_calls(
    make_client, tmp_path, name: str, content: bytes | None, status: int, code: str
) -> None:
    client, _ = make_client()
    path = tmp_path / name
    if content is not None:
        path.write_bytes(content)
    response = client.post("/api/audit", json={"path": str(path)}, headers=HEADERS)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert client.get("/api/cost").json()["total"]["calls"] == 0


def test_missing_file_inside_message_is_task_error_404(make_client) -> None:
    client, _ = make_client(guard=lambda: FakeChat(content=IN_SCOPE))
    task_id = _start(client, message="audit no_such_page.html")
    result = _wait(client, task_id)
    assert result["status"] == "error"
    assert result["error"]["status"] == 404
    assert result["error"]["code"] == "file_not_found"
    assert "check the path and try again" in result["error"]["message"]


def _status_error(cls: type[openai.APIStatusError], status: int) -> Exception:
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    return cls("err", response=httpx.Response(status, request=request), body=None)


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (lambda: _status_error(openai.AuthenticationError, 401), 401, "key_invalid"),
        (lambda: _status_error(openai.APIStatusError, 402), 402, "no_credit"),
        (lambda: _status_error(openai.RateLimitError, 429), 429, "rate_limit"),
        (
            lambda: openai.APIConnectionError(
                request=httpx.Request("POST", "https://x")
            ),
            503,
            "network",
        ),
        (lambda: RuntimeError("secret internals"), 500, "internal"),
    ],
)
def test_model_errors_become_json_errors(
    make_client, error: Callable[[], Exception], status: int, code: str
) -> None:
    client, _ = make_client(guard=lambda: FakeChat(error=error()))
    task_id = _start(client, message="audit a.html")
    result = _wait(client, task_id)
    assert result["status"] == "error"
    assert result["error"]["status"] == status
    assert result["error"]["code"] == code
    assert "secret internals" not in json.dumps(result)
    events = _events(client, task_id)
    assert [e["type"] for e in events[-2:]] == ["error", "done"]


# --------------------------------------------------------------------------- upload


def test_upload_report_is_a_download_and_the_copy_is_removed(
    make_client, tmp_path
) -> None:
    client, _ = make_client()
    response = client.post(
        "/api/audit/upload",
        files={"file": ("page_seo.html", SEO_PAGE.read_bytes(), "text/html")},
        data={"message": "focus on SEO"},
        headers=HEADERS,
    )
    assert response.status_code == 202, response.text
    copy = Path(response.json()["page_path"])
    assert copy.parent.parent == tmp_path / "uploads"
    assert copy.name == "page_seo.html"
    task_id = response.json()["task_id"]
    waiting = _wait(client, task_id)
    assert waiting["status"] == "waiting"
    assert waiting["message"] == f'audit "{copy}" focus on SEO'
    assert (
        waiting["question"] == "Save the report as page_seo.report.md (download)? [Y/N]"
    )
    assert waiting["source"] == "upload"
    # No download before the user answers the interrupt.
    early = client.get(f"/api/tasks/{task_id}/download")
    assert early.status_code == 409
    assert early.json()["error"]["code"] == "not_saved"

    client.post(f"/api/tasks/{task_id}/resume", json={"approve": True}, headers=HEADERS)
    result = _events(client, task_id)[-1]["result"]
    assert result["saved_path"] == ""
    assert result["reply"].startswith("Report approved")
    assert not copy.with_name("page_seo.report.md").exists()
    assert not copy.parent.exists()  # the temp copy is gone once the task ends
    download = client.get(result["download_url"])
    assert download.status_code == 200
    assert download.headers["content-disposition"] == (
        'attachment; filename="page_seo.report.md"'
    )
    assert download.headers["content-type"].startswith("text/markdown")
    assert download.text == result["report"]


def test_upload_dir_defaults_to_temp(monkeypatch) -> None:
    monkeypatch.delenv("LP_UPLOAD_DIR", raising=False)
    root = api.upload_dir()
    assert root == Path(tempfile.gettempdir()) / "lp-auditor" / "uploads"
    repo = Path(__file__).resolve().parent.parent
    assert not root.resolve().is_relative_to(repo)


def test_declined_report_cannot_be_downloaded(make_client, tmp_path) -> None:
    client, _ = make_client()
    task_id = _start(client, path=str(_page(tmp_path)))
    _wait(client, task_id)
    client.post(
        f"/api/tasks/{task_id}/resume", json={"approve": False}, headers=HEADERS
    )
    result = _events(client, task_id)[-1]["result"]
    assert result["download_url"] == ""
    assert client.get(f"/api/tasks/{task_id}/download").status_code == 409


def test_upload_name_cannot_leave_the_upload_folder(make_client, tmp_path) -> None:
    client, _ = make_client()
    response = client.post(
        "/api/audit/upload",
        files={"file": ("../../evil.html", SEO_PAGE.read_bytes(), "text/html")},
        headers=HEADERS,
    )
    assert response.status_code == 202
    copy = Path(response.json()["page_path"]).resolve()
    copy.relative_to((tmp_path / "uploads").resolve())
    assert copy.name == "evil.html"
    assert not (tmp_path / "evil.html").exists()


@pytest.mark.parametrize(
    ("name", "content", "status", "code"),
    [
        ("shell.php", b"<?php ?>", 415, "not_html"),
        ("page.html.exe", b"MZ", 415, "not_html"),
        ("big.html", b"a" * (2 * 1024 * 1024 + 1), 413, "file_too_big"),
        ("empty.html", b"   ", 400, "empty_file"),
    ],
)
def test_upload_rejects_bad_files(
    make_client, tmp_path, name: str, content: bytes, status: int, code: str
) -> None:
    client, _ = make_client()
    response = client.post(
        "/api/audit/upload",
        files={"file": (name, content, "application/octet-stream")},
        headers=HEADERS,
    )
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert not list(tmp_path.glob("uploads/*/*"))


def test_upload_without_key_writes_nothing(make_client, tmp_path) -> None:
    client, _ = make_client(api_key="")
    response = client.post(
        "/api/audit/upload",
        files={"file": ("page.html", b"<html></html>", "text/html")},
        headers=HEADERS,
    )
    assert response.status_code == 401
    assert not (tmp_path / "uploads").exists()


# --------------------------------------------------------------------------- questions


def test_question_is_answered_with_context_line(make_client) -> None:
    client, _ = make_client(
        guard=lambda: FakeChat(content=QUESTION),
        writer_chat=lambda: FakeChat(content=ANSWER),
    )
    task_id = _start(client, message="why does image alt text matter?")
    result = _wait(client, task_id)
    assert result["status"] == "done"
    assert result["intent"] == "question"
    assert result["outcome"] == "answered"
    assert result["nodes"] == ["input_guard", "retrieve_rules", "answer_question"]
    assert result["answer"] == ANSWER
    assert result["context"].startswith("Context: rules ")
    assert result["retrieved_rules"]  # BM25 found rules for the question
    assert result["report"] == "" and result["download_url"] == ""
    events = _events(client, task_id)
    assert [e["ids"] for e in events if e["type"] == "rules"] == [
        result["retrieved_rules"]
    ]


def test_question_about_report_before_any_audit_gets_no_report(make_client) -> None:
    client, _ = make_client(guard=lambda: FakeChat(content=QUESTION))
    task_id = _start(client, message="how do I fix the first issue in the report?")
    result = _wait(client, task_id)
    assert result["status"] == "done"
    assert result["nodes"] == ["input_guard", "no_report"]
    assert result["answer"] == NO_AUDIT_TEXT.strip()
    assert result["context"] == ""
    assert client.get("/api/cost").json()["total"]["calls"] == 1  # the guard only


def test_question_after_audit_uses_the_last_report(make_client, tmp_path) -> None:
    writer = ScriptedChat([WRITER, ANSWER])
    client, backend = make_client(
        guard=lambda: ScriptedChat([IN_SCOPE, CLEAN_PAGE, QUESTION]),
        writer_chat=lambda: writer,
    )
    audit_id = _start(client, path=str(_page(tmp_path)))
    _wait(client, audit_id)
    client.post(
        f"/api/tasks/{audit_id}/resume", json={"approve": False}, headers=HEADERS
    )
    report = _events(client, audit_id)[-1]["result"]["report"]
    assert backend.session().last_report == report  # kept even when not saved

    task_id = _start(client, message="how do I fix the first issue in the report?")
    result = _wait(client, task_id)
    assert result["nodes"] == ["input_guard", "retrieve_rules", "answer_question"]
    assert result["context"].endswith("last audit report")
    prompt = writer.calls[-1][-1].content
    assert "Landing Page Audit: page_seo.html" in prompt

    client.post("/api/session/new", headers=HEADERS)
    assert backend.session().last_report == ""


def test_split_context() -> None:
    assert split_context("Use alt.\n\nContext: rules A11Y-01") == (
        "Use alt.",
        "Context: rules A11Y-01",
    )
    assert split_context("No audit yet - run: audit <path>") == (
        "No audit yet - run: audit <path>",
        "",
    )
    assert split_context("Context: none") == ("Context: none", "")


@pytest.mark.parametrize(
    ("path", "kind", "name"),
    [
        (r"C:\pages\promo.html", "audit", "promo.report.md"),
        ('C:\\x\\a"b;c.html', "audit", "a_b_c.report.md"),
        ("../../..", "audit", "page.report.md"),
        ("", "audit", "page.report.md"),
        (r"C:\docs\session-summary-1.txt", "summary", "session-summary-1.txt"),
    ],
)
def test_download_name_is_safe(path: str, kind: str, name: str) -> None:
    assert download_name(path, kind) == name


# --------------------------------------------------------------------------- session


def test_models_cost_and_new_session(make_client, tmp_path) -> None:
    client, _ = make_client()
    models = client.get("/api/models").json()
    assert models["profile"] == "free"
    assert [r["role"] for r in models["roles"]] == ["guard", "writer", "evaluator"]
    assert models["text"].startswith("Profile: free")

    task_id = _start(client, path=str(_page(tmp_path)))
    _wait(client, task_id)
    client.post(
        f"/api/tasks/{task_id}/resume", json={"approve": False}, headers=HEADERS
    )
    _events(client, task_id)
    cost = client.get("/api/cost").json()
    assert cost["total"]["calls"] == 4
    assert cost["line"].startswith("[COST] total $")
    assert "Session: [COST]" in cost["table"]

    cleared = client.post("/api/session/new", headers=HEADERS)
    assert cleared.status_code == 200
    assert client.get("/api/cost").json()["total"]["calls"] == 0
    assert client.get(f"/api/tasks/{task_id}").status_code == 404


def test_new_session_cancels_a_waiting_task(make_client, tmp_path) -> None:
    client, _ = make_client()
    task_id = _start(client, path=str(_page(tmp_path)))
    _wait(client, task_id)
    assert client.post("/api/session/new", headers=HEADERS).status_code == 200
    assert not (tmp_path / "page_seo.report.md").exists()
    assert _start(client, path=str(_page(tmp_path)))  # not busy any more


def test_summary_needs_tasks(make_client) -> None:
    client, _ = make_client()
    response = client.post("/api/summary", headers=HEADERS)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_tasks"


def test_summary_asks_before_writing(make_client, tmp_path) -> None:
    client, _ = make_client()
    task_id = _start(client, path=str(_page(tmp_path)))
    _wait(client, task_id)
    client.post(
        f"/api/tasks/{task_id}/resume", json={"approve": False}, headers=HEADERS
    )
    _events(client, task_id)

    preview = client.get("/api/summary").json()
    assert preview["has_tasks"] is True
    assert "Tasks: 1 (audited 1, answered 0, refused 0, errors 0)" in preview["text"]

    started = client.post("/api/summary", headers=HEADERS)
    assert started.status_code == 202
    summary_id = started.json()["task_id"]
    waiting = _wait(client, summary_id)
    assert waiting["status"] == "waiting"
    assert waiting["question"].startswith("Save session summary to ")
    assert "LP Auditor Agent - session summary" in waiting["summary"]
    assert not list((tmp_path / "summaries").iterdir())

    client.post(
        f"/api/tasks/{summary_id}/resume", json={"approve": True}, headers=HEADERS
    )
    result = _events(client, summary_id)[-1]["result"]
    saved = Path(result["saved_path"])
    assert saved.parent == tmp_path / "summaries"
    assert saved.read_text(encoding="utf-8").startswith("LP Auditor Agent")
    download = client.get(result["download_url"])
    assert download.status_code == 200
    assert saved.name in download.headers["content-disposition"]
    assert download.text.startswith("LP Auditor Agent")


# --------------------------------------------------------------------------- RAG


def test_rag_lists_rules_and_searches(make_client) -> None:
    client, _ = make_client(api_key="")  # deterministic, needs no key
    info = client.get("/api/rag").json()
    assert info["count"] == len(info["rules"]) == 25
    assert {"id": "SEO-01", "title": "Missing page title"}.items() <= info["rules"][
        0
    ].items()
    found = client.get("/api/rag/search", params={"q": "image alt text", "k": 2}).json()
    assert 1 <= len(found["results"]) <= 2
    assert found["results"][0]["text"].startswith("### ")


# --------------------------------------------------------------------------- errors


@pytest.mark.parametrize(
    ("text", "status", "code"),
    [
        ("File not found: x - check", 404, "file_not_found"),
        ("Not an HTML file: x - give", 415, "not_html"),
        ("File too big: 3 MB - the limit", 413, "file_too_big"),
        ("No file path in the message", 400, "no_path"),
        ("Something else", 500, "task_failed"),
    ],
)
def test_classify_state_error(text: str, status: int, code: str) -> None:
    error = classify_state_error(text)
    assert (error.status, error.code, error.message) == (status, code, text)


def test_classify_error_covers_cli_cases() -> None:
    assert classify_error(ApiKeyError("No OpenRouter API key - add")).status == 401
    assert classify_error(ApiKeyError("Cannot reach OpenRouter")).code == "network"
    assert classify_error(BudgetExceededError("Cost limit reached")).status == 409
    assert (
        classify_error(ModelsUnavailableError("check your network")).code == "network"
    )
    assert classify_error(ApiError(418, "x", "y")).status == 418
    timeout = classify_error(ModelTimeoutError("a/writer:free", 60))
    assert (timeout.status, timeout.code) == (504, "timeout")
    assert "did not answer within 60s" in timeout.message


def test_session_start_failure_is_clear_json(make_client) -> None:
    client, backend = make_client()

    def broken(_: str) -> Session:
        raise ModelsUnavailableError(
            "Cannot read the OpenRouter model list - check your network connection"
        )

    backend._factory = broken
    response = client.get("/api/models")
    assert response.status_code == 503
    assert response.json()["error"] == {
        "code": "network",
        "message": "Cannot read the OpenRouter model list - check your network connection",
    }


# --------------------------------------------------------------------------- UI card data


def test_findings_event_comes_before_the_save_question(make_client, tmp_path) -> None:
    client, _ = make_client()
    task_id = _start(client, message=f"audit {_page(tmp_path)}")
    assert _wait(client, task_id)["status"] == "waiting"
    events = _events(client, task_id, stop_on_wait=True)
    types = [e["type"] for e in events]
    found = events[types.index("findings")]
    assert types.index("findings") < types.index("report") < types.index("interrupt")
    assert found["score"] == {"passed": 18, "total": 24}
    findings = found["findings"]
    assert len(findings) == 6
    first = findings[0]
    assert first["rule_id"] == "SEO-01"
    assert first["title"] == "Missing page title"
    assert first["why"].startswith("The title is the main line")
    assert first["fix"].startswith("Add a unique `<title>`")
    assert first["element"].startswith("<head")
    ranks = [api_session.SEVERITY_RANK[f["severity"]] for f in findings]
    assert ranks == sorted(ranks)
    result = client.get(f"/api/tasks/{task_id}").json()
    assert result["findings"] == findings
    assert result["score"] == found["score"]


def test_question_has_no_findings_or_score(make_client) -> None:
    client, _ = make_client(guard=lambda: ScriptedChat([QUESTION]))
    task_id = _start(client, message="why does alt text matter?")
    events = _events(client, task_id)
    assert "findings" not in [e["type"] for e in events]
    assert events[-1]["result"]["score"] is None


def test_rule_field_reads_one_line() -> None:
    text = "### X t\nSeverity: low\nWhy: Because.\nFix: Do it."
    assert api_session.rule_field(text, "Why") == "Because."
    assert api_session.rule_field(text, "Fix") == "Do it."
    assert api_session.rule_field(text, "Detection") == ""


def test_samples_lists_the_bundled_page(make_client) -> None:
    client, _ = make_client()
    body = client.get("/api/samples").json()
    assert body["samples"] == [
        {
            "id": "page_a11y",
            "name": "page_a11y.html",
            "label": "Sample page with accessibility issues",
        }
    ]


def test_samples_found_inside_the_exe_bundle(monkeypatch, tmp_path) -> None:
    (tmp_path / "samples").mkdir()
    (tmp_path / "samples" / "page_a11y.html").write_text("<html></html>")
    monkeypatch.setattr(api.sys, "_MEIPASS", str(tmp_path), raising=False)
    assert api.sample_path("page_a11y") == tmp_path / "samples" / "page_a11y.html"


def test_sample_audit_runs_on_a_temp_copy(make_client, tmp_path) -> None:
    client, _ = make_client()
    response = client.post(
        "/api/audit/sample", json={"id": "page_a11y"}, headers=HEADERS
    )
    assert response.status_code == 202, response.text
    copy = Path(response.json()["page_path"])
    assert copy.parent.parent == tmp_path / "uploads"
    task_id = response.json()["task_id"]
    waiting = _wait(client, task_id)
    assert waiting["status"] == "waiting"
    assert waiting["source"] == "upload"
    assert "(download)" in waiting["question"]
    client.post(
        f"/api/tasks/{task_id}/resume", json={"approve": False}, headers=HEADERS
    )
    _events(client, task_id)
    assert not copy.parent.exists()
    assert not (FIXTURES / "page_a11y.report.md").exists()


@pytest.mark.parametrize("sample_id", ["nope", "../.env", "page_a11y.html", ""])
def test_unknown_sample_is_404(make_client, sample_id: str) -> None:
    client, _ = make_client()
    response = client.post("/api/audit/sample", json={"id": sample_id}, headers=HEADERS)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "sample_not_found"
