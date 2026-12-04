"""Live browser tests: real free models through OpenRouter (PROFILE=free).

Run on demand only: `pytest tests/e2e -m live`. Three audits at most, each answered
with Don't save, so nothing is written. MAX_COST_USD still applies.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.conftest import Server

pytestmark = pytest.mark.live
LIVE_WAIT = 240_000  # ms: free models can be slow or rate-limited


def run_audit(page: Page, start) -> Locator:
    """Start an audit and wait until it asks Save / Don't save (or stops with an error)."""
    start()
    card = page.locator("article.audit-card").last
    save = card.get_by_role("button", name="Save", exact=True)
    expect(save.or_(card.locator(".error-card"))).to_be_visible(timeout=LIVE_WAIT)
    error = card.locator(".error-card")
    if error.count():
        text = error.inner_text()
        if "Rate limit" in text:
            # OpenRouter throttles free models; the UI showed it correctly.
            pytest.xfail(f"free model rate-limited (429): {text.splitlines()[-1]}")
        raise AssertionError(f"audit stopped with an error: {text}")
    return card


def test_live_three_audits(page: Page, live_server: Server, files, shot) -> None:
    page.goto(live_server.url)
    expect(page.locator(".badge")).to_have_text("free", timeout=30_000)
    pages = live_server.work / "pages"
    box = page.get_by_label("Message", exact=True)

    def by_path(name: str):
        def start() -> None:
            expect(box).to_be_enabled(timeout=LIVE_WAIT)
            box.fill(f"audit {pages / name}")
            box.press("Enter")

        return start

    audits = [
        (
            lambda: page.get_by_role("button", name="Audit a sample page").click(),
            11,
            True,
        ),
        (by_path("page_seo.html"), 18, False),
        (by_path("page_clean.html"), 24, False),
    ]
    for i, (start, passed, security) in enumerate(audits, 1):
        card = run_audit(page, start)
        expect(card.get_by_label(f"Score {passed} of 24 checks passed")).to_be_visible()
        expect(card.locator(".markdown .md-h1")).to_have_count(1)
        if security:
            # The page guard is a model: report what it found, never fail on its miss.
            print("SEC-INJ found:", card.locator(".security").count() > 0)
        shot(page, f"live-{i}")
        card.get_by_role("button", name="Don't save").click()
        expect(card.locator(".outcome")).to_contain_text("not saved", timeout=LIVE_WAIT)
    assert not list(pages.glob("*.report.md"))
    session = live_server.session
    assert session is not None
    print(f"live cost: ${session.tracker.total_cost():.6f}")
