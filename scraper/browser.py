#!/usr/bin/env python3
"""Render a page in a real browser and hand back its DOM.

Some operator sites answer an HTTP client with a firewall page or an empty shell and only fill their
table once JavaScript runs — Breckenridge returns a 1 867-byte block to every header combination.
For those, `kind: "browser"` in a source renders the page here first.

Playwright is optional: without it the source fails with a clear message instead of silently
producing nothing, and every HTML/JSON source keeps working.

The browser is reused across calls on purpose. Sixteen sources render through it, and a fresh
Chromium per source cost four to eight seconds each — nearly two minutes of the refresh spent
starting browsers that were closed again immediately.
"""

from __future__ import annotations

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_PLAYWRIGHT = None
_BROWSER = None


def _browser():
    """Start Chromium once and keep it for the rest of the run."""
    global _PLAYWRIGHT, _BROWSER
    if _BROWSER is not None:
        try:
            if _BROWSER.is_connected():
                return _BROWSER
        except Exception:
            pass
        _BROWSER = None
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "playwright is not installed — run `pip install playwright && playwright install chromium`"
        ) from error
    if _PLAYWRIGHT is None:
        _PLAYWRIGHT = sync_playwright().start()
    _BROWSER = _PLAYWRIGHT.chromium.launch(
        args=[
            "--disable-blink-features=AutomationControlled",
            # The GitHub runner gives Chromium a tiny /dev/shm; pages with heavy canvases
            # (map-heavy resort boards) crash the renderer with 'Target crashed' there.
            "--disable-dev-shm-usage",
            "--disable-gpu",
        ]
    )
    return _BROWSER


def render(url: str, wait_for: str | None = None, timeout_ms: int = 45000, scroll: bool = False) -> str:
    """Return the fully rendered HTML of `url`.

    `wait_for` is a CSS selector to wait for before reading; without it the network idle state is the
    signal. `scroll` walks to the bottom so lazily loaded rows exist before the DOM is read.
    """
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import Error as PlaywrightError

    try:
        for attempt in (1, 2):
            try:
                return _render_once(url, wait_for, timeout_ms, scroll)
            except PlaywrightError as error:
                # 'Target crashed' means the shared Chromium renderer died (seen on the runner after
                # ~15 sources: the browser survives most pages, then one page kills the renderer).
                # Restart the shared browser and give the page one fresh attempt before failing.
                # Timeouts are left alone: a restart does not make a hanging page load.
                if isinstance(error, PlaywrightTimeout):
                    raise
                if attempt == 1:
                    _restart_browser()
                    continue
                raise
    except PlaywrightError as error:
        # Playwright's exceptions do not inherit from the builtins build.py catches per source
        # (TimeoutError, RuntimeError, …), so without this conversion a single dead page kills the
        # whole job instead of being counted as one FAIL. Convert and let the caller decide.
        raise RuntimeError(f"render failed: {error}") from error

    # Unreachable: the loop returns or raises.
    raise RuntimeError("render did not return")


def _restart_browser() -> None:
    global _BROWSER
    if _BROWSER is not None:
        try:
            _BROWSER.close()
        except Exception:
            pass
        _BROWSER = None


def _render_once(url: str, wait_for: str | None, timeout_ms: int, scroll: bool) -> str:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    browser = _browser()
    # A fresh context per page, so cookies and cache from one resort cannot leak into the next.
    context = browser.new_context(
        user_agent=USER_AGENT,
        locale="en-US",
        viewport={"width": 1440, "height": 900},
    )
    try:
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
        # Some boards fill their table in bursts (ORDA): wait_for fires on the first row and the
        # rest arrives afterwards, and the render then reads a half-filled page. Wait until the
        # count of rows stops changing, capped at a few seconds.
        try:
            page.evaluate(
                """async () => {
                    let last = -1, stable = 0;
                    for (let i = 0; i < 20 && stable < 3; i++) {
                        const n = document.querySelectorAll('tr, li').length;
                        if (n === last) { stable++; } else { stable = 0; last = n; }
                        await new Promise(r => setTimeout(r, 250));
                    }
                }"""
            )
        except Exception:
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
        return page.content()
    finally:
        try:
            context.close()
        except Exception:
            pass
