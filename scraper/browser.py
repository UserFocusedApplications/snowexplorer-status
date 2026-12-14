#!/usr/bin/env python3
"""Render a page in a real browser and hand back its DOM.

Some operator sites answer an HTTP client with a firewall page or an empty shell and only fill their
table once JavaScript runs — Breckenridge returns a 1 867-byte block to every header combination.
For those, `kind: "browser"` in a source renders the page here first.

Playwright is optional: without it the source fails with a clear message instead of silently
producing nothing, and every HTML/JSON source keeps working.
"""

from __future__ import annotations

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def render(url: str, wait_for: str | None = None, timeout_ms: int = 45000, scroll: bool = False) -> str:
    """Return the fully rendered HTML of `url`.

    `wait_for` is a CSS selector to wait for before reading; without it the network idle state is the
    signal. `scroll` walks to the bottom so lazily loaded rows exist before the DOM is read.
    """
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeout
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "playwright is not installed — run `pip install playwright && playwright install chromium`"
        ) from error

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(
            user_agent=USER_AGENT,
            locale="en-US",
            viewport={"width": 1440, "height": 900},
        )
        page = context.new_page()
        page.set_default_timeout(timeout_ms)
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        # networkidle never arrives on pages with an analytics beacon or an open websocket, and one
        # such page used to kill the entire refresh: Playwright's TimeoutError does not inherit from
        # Python's builtin, so the per-source handler in build.py never saw it. Whatever rendered by
        # the deadline is still worth reading — the extraction decides whether it contains rows.
        try:
            if wait_for:
                page.wait_for_selector(wait_for, timeout=timeout_ms)
            else:
                page.wait_for_load_state("networkidle", timeout=timeout_ms)
        except PlaywrightTimeout:
            pass
        if scroll:
            page.evaluate(
                """async () => {
                    const step = 600;
                    for (let y = 0; y < document.body.scrollHeight; y += step) {
                        window.scrollTo(0, y);
                        await new Promise(r => setTimeout(r, 120));
                    }
                    window.scrollTo(0, 0);
                }"""
            )
        html = page.content()
        browser.close()
        return html
