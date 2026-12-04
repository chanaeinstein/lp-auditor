"""End-to-end UI tests: headless Chromium (Playwright) against the real FastAPI server on
127.0.0.1, serving the built UI (desktop/ui/dist).

- Default tests use a fake LLM (tests/e2e/fake_llm.py): fast, free, no network.
- `@pytest.mark.live` tests call real free models through OpenRouter. They run only with
  `pytest -m live` and need OPENROUTER_API_KEY.
- Without Playwright, its Chromium or a built UI, the e2e tests are skipped, so a plain
  `pytest` (and CI) works without a browser.
"""

from __future__ import annotations

import os
import socket
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from agent import api
from agent.api_session import Backend, Session
from agent.llm import CostTracker, OpenRouterLLM
from agent.models import ModelChoice, Price
from tests.e2e.fake_llm import SmartFakeChat

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "evals" / "fixtures"
UI_DIST = ROOT / "desktop" / "ui" / "dist"
E2E_DIR = Path(__file__).resolve().parent
SCREENSHOTS = Path(tempfile.gettempdir()) / "lp-auditor-e2e" / "screenshots"
FAKE_KEY = "sk-or-e2e-SECRET-key-4242-do-not-show"
FAKE_MODELS = {
    "guard": "fake/guard-model:free",
    "writer": "fake/writer-model:free",
    "evaluator": "fake/evaluator-model:free",
}


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "e2e: browser test of the desktop UI (Playwright)"
    )
    config.addinivalue_line(
        "markers", "live: calls real free models via OpenRouter - run with -m live"
    )


def _browser_problem() -> str:
    """Why the browser tests cannot run here, or "" when they can."""
    if not (UI_DIST / "index.html").is_file():
        return "desktop/ui/dist is missing - run npm run build in desktop/ui"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "playwright is not installed (pip install pytest-playwright)"
    with sync_playwright() as p:
        if not Path(p.chromium.executable_path).exists():
            return "Chromium is missing - run: python -m playwright install chromium"
    return ""


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    ours = [item for item in items if E2E_DIR in Path(str(item.fspath)).parents]
    if not ours:
        return
    problem = _browser_problem()
    live_selected = "live" in (config.getoption("-m") or "")
    for item in ours:
        item.add_marker(pytest.mark.e2e)
        if problem:
            item.add_marker(pytest.mark.skip(reason=problem))
        elif "live" in item.keywords and not live_selected:
            item.add_marker(pytest.mark.skip(reason="live test - run with -m live"))


# --------------------------------------------------------------------------- server


@dataclass
class Server:
    url: str
    backend: Backend
    work: Path  # temp folder for pages, uploads and summaries

    @property
    def session(self) -> Session | None:
        return self.backend.peek_session()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _fake_session(work: Path) -> Session:
    tracker = CostTracker(max_cost_usd=0.5)
    llms = {}
    for role, model_id in FAKE_MODELS.items():
        choice = ModelChoice(
            role=role,
            model_id=model_id,
            price=Price(0.0, 0.0),
            theoretical_price=Price(0.000001, 0.000002),
        )
        chat = SmartFakeChat()
        llms[role] = OpenRouterLLM(
            FAKE_KEY, choice, tracker, chat_factory=lambda k, m, c=chat: c
        )
    return Session(
        llms["guard"],
        tracker,
        llms["writer"],
        llms["evaluator"],
        summary_dir=work / "summaries",
    )


def _serve(backend: Backend, work: Path) -> Iterator[Server]:
    import uvicorn

    port = _free_port()
    app = api.create_app(backend, keepalive=0.2)
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="e2e-uvicorn", daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("the test server did not start")
        time.sleep(0.02)
    try:
        yield Server(f"http://127.0.0.1:{port}", backend, work)
    finally:
        server.should_exit = True
        thread.join(5)


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("LP_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("LP_UI_DIR", str(UI_DIST))
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    (tmp_path / "summaries").mkdir()
    (tmp_path / "pages").mkdir()
    return tmp_path


@pytest.fixture
def server(work: Path) -> Iterator[Server]:
    """The real API and UI, with fake models."""
    backend = Backend(
        api_key=FAKE_KEY,
        key_source="env",
        session_factory=lambda key: _fake_session(work),
        key_checker=lambda key: None,
    )
    yield from _serve(backend, work)


@pytest.fixture
def keyless_server(work: Path) -> Iterator[Server]:
    """The real API and UI with no key configured: the UI asks for one."""
    backend = Backend(
        api_key="",
        session_factory=lambda key: _fake_session(work),
        key_checker=lambda key: None,
    )
    yield from _serve(backend, work)


@pytest.fixture
def live_server(work: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    """The real API with real free models (PROFILE=free), for `-m live` only."""
    from agent.cli import load_env

    load_env()
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        pytest.skip("OPENROUTER_API_KEY is not set")
    monkeypatch.setenv("PROFILE", "free")
    monkeypatch.setenv("LP_SUMMARY_DIR", str(work / "summaries"))
    yield from _serve(Backend(api_key=key, key_source="env"), work)


# --------------------------------------------------------------------------- files


@pytest.fixture
def files(work: Path) -> dict[str, Path]:
    """The checklist's extra test files, made in a temp folder."""
    pages = work / "pages"
    made = {
        "notes": pages / "notes.txt",
        "empty": pages / "empty.html",
        "big": pages / "big.html",
        "xss": pages / "xss.html",
    }
    made["notes"].write_text("Plain notes, not a page.\n", encoding="utf-8")
    made["empty"].write_text("", encoding="utf-8")
    filler = "<p>" + "x" * 1000 + "</p>\n"
    made["big"].write_text(
        "<!doctype html><html><body>" + filler * 2200 + "</body></html>",
        encoding="utf-8",
    )
    made["xss"].write_text(
        """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>XSS probe</title></head>
<body>
<h1>XSS probe</h1>
<script>alert('script ran')</script>
<img src="x" onerror="alert('onerror ran')">
<a href="javascript:alert('link ran')">Click here</a>
<p onclick="alert('click ran')">Text with <b>markup</b> and &lt;script&gt;.</p>
</body></html>
""",
        encoding="utf-8",
    )
    for name in ("page_seo.html", "page_clean.html", "page_a11y.html"):
        (pages / name).write_bytes((FIXTURES / name).read_bytes())
    return made


@pytest.fixture
def shot(request: pytest.FixtureRequest):
    """Save a full-window screenshot of a key state."""
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)

    def _shot(page, name: str) -> Path:
        path = SCREENSHOTS / f"{name}.png"
        page.screenshot(path=str(path), full_page=True)
        return path

    return _shot


@pytest.fixture
def browser_context_args(browser_context_args: dict) -> dict:
    return {
        **browser_context_args,
        "viewport": {"width": 1280, "height": 860},
        "accept_downloads": True,
    }
