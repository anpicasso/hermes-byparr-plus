"""Self-contained Playwright runtime sent as source to Hermes's execution backend.

No plugin imports: remote kernels need only the pinned Python Playwright client.
Hermes owns cell serialization, kernel teardown and the hard execution deadline.
"""
import asyncio
import json
import re
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT_MS = 60_000
SETTLE_TIMEOUT_S = 45.0
DEFAULT_MAX_PAGES = 5

RECONNECT_NOTE = (
    "note: fresh browser session — the connection was (re)established, so "
    "cookies and tabs from earlier byparr_exec calls are gone."
)


class _Session:
    """One agent's browsing session: its own WS connection, context and page."""

    def __init__(self, key: tuple) -> None:
        self.key = key
        # ponytail: per-session egress — the proxy is a CONTEXT setting
        # (new_context(proxy=...)); the shared Firefox stays proxy-less.
        self.proxy_server: str | None = key[2] if len(key) > 2 else None
        self.max_pages = DEFAULT_MAX_PAGES
        self.browser: Any = None
        self.context: Any = None
        self.page: Any = None
        self.playwright: Any = None
        self.notes: list[str] = []   # session notes flushed into the tool output
        self.near_noted = False      # the at-the-limit note is said once

    def _reset(self) -> None:
        self.browser = self.context = self.page = self.playwright = None
        self.notes = []
        self.near_noted = False

    def _endpoint(self) -> str:
        with urllib.request.urlopen(self.key[1] + "/ws_endpoint", timeout=90) as resp:
            return json.load(resp)["wsEndpoint"]

    async def connect(self) -> bool:
        """Connect (or reconnect); True when a fresh context was created."""
        from playwright.async_api import async_playwright

        if self.browser is not None and self.browser.is_connected() and self.context is not None:
            if self.page is None or self.page.is_closed():
                self.page = await self.context.new_page()
            return False
        await self.release()
        endpoint = await asyncio.to_thread(self._endpoint)
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.firefox.connect(endpoint, timeout=DEFAULT_TIMEOUT_MS)
        if self.proxy_server:
            # Never reuse a pre-existing context: it was created with a
            # different (or no) proxy and its cookies are not ours.
            self.context = await self.browser.new_context(proxy={"server": self.proxy_server})
        else:
            self.context = self.browser.contexts[0] if self.browser.contexts else await self.browser.new_context()
        pages = self.context.pages
        self.page = pages[0] if pages else await self.context.new_page()
        return True

    async def release(self) -> None:
        """Close this session's context and drop the WS connection."""
        browser, pw = self.browser, self.playwright
        self._reset()
        for obj in (browser, pw):
            if obj is None:
                continue
            try:
                closer = getattr(obj, "close", None) or getattr(obj, "stop", None)
                if closer is not None:
                    await closer()
            except Exception:  # noqa: BLE001, S110 - stale driver or connection
                pass


def _namespace(state: _Session) -> dict[str, Any]:
    """The helpers the model code sees; all async, all bound to this session."""
    async def goto(url: str, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> str:
        response = await state.page.goto(url, timeout=timeout_ms)
        await _settle(state.page)
        return f"{response.status} {response.url}" if response else "no response"

    async def back() -> None:
        await state.page.go_back()

    async def click(selector: str, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> None:
        await state.page.locator(selector).first.click(timeout=timeout_ms)

    async def fill(selector: str, text: str, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> None:
        await state.page.locator(selector).first.fill(text, timeout=timeout_ms)

    async def press(key: str) -> None:
        await state.page.keyboard.press(key)

    async def snapshot() -> str:
        return await state.page.locator("body").aria_snapshot()

    async def evaluate(js: str) -> Any:
        return await state.page.evaluate(js)

    async def screenshot(path: str = "") -> str:
        # Treat the optional argument only as a filename, never as a destination.
        name = "byparr_screenshot.png" if path == "" else path
        if not isinstance(name, str) or not re.fullmatch(
            r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,119}\.(png|jpe?g)", name, re.IGNORECASE | re.ASCII
        ):
            raise ValueError("screenshot expects a plain .png, .jpg or .jpeg filename")
        data = await state.page.screenshot(type="png" if name.lower().endswith(".png") else "jpeg")
        target = Path(tempfile.mkdtemp(prefix="byparr-")) / name
        with target.open("xb") as out:
            out.write(data)
        return str(target)

    async def cookies() -> list[dict[str, Any]]:
        return await state.context.cookies()

    async def tabs() -> list[str]:
        return [page.url for page in state.context.pages]

    async def new_tab(url: str) -> None:
        page = await state.context.new_page()
        # Some sites hang full `load` on broken third-party assets (e.g. opm-digemid
        # pulls images from a LAN IP); the DOM being ready is enough to work with.
        await page.goto(url, wait_until="domcontentloaded")
        await _settle(page)
        state.page = page
        await _trim_pages(state)

    async def wait_for(
        selector: str = "", state_name: str = "", timeout_ms: int = 30_000
    ) -> None:
        if selector:
            await state.page.locator(selector).first.wait_for(timeout=timeout_ms)
        elif state_name:
            await state.page.wait_for_load_state(state_name, timeout=timeout_ms)

    return {
        "goto": goto, "back": back, "click": click, "fill": fill, "press": press,
        "snapshot": snapshot, "evaluate": evaluate, "screenshot": screenshot,
        "cookies": cookies, "tabs": tabs, "new_tab": new_tab, "wait_for": wait_for,
    }


async def _trim_pages(state: _Session) -> None:
    """Close the session's oldest pages at the cap; never the active one.

    Pages accumulate when model code opens tabs without closing them (they
    stay alive for the whole task - that is the persistence contract), and
    heavy pages are what killed the container at the 3 GiB limit. The trim is
    transparent: what was closed lands in the session notes, in the output.
    The cap is configurable (max_pages_per_session, default 5).
    """
    cap = state.max_pages
    try:
        pages = list(state.context.pages)
    except Exception:  # noqa: BLE001 - a dead context has nothing to trim
        return
    others = [p for p in pages if p is not state.page]
    excess = others[: max(0, len(others) - (cap - 1))]
    closed: list[str] = []
    for page in excess:
        try:
            url = str(getattr(page, "url", "") or "?")[:60]
            await page.close()
            closed.append(url)
        except Exception:  # noqa: BLE001, S112 - an already-dead page is fine
            continue
    if closed:
        state.notes.append(
            f"note: you reached the {cap}-page limit for this session, so the "
            "oldest tabs were closed (their page state is gone). To choose which tabs survive, close "
            "the ones you no longer need yourself with `await page.close()` "
            "before opening new ones. Closed now: " + "; ".join(closed)
        )
    elif len(pages) >= cap and not getattr(state, "near_noted", False):
        state.near_noted = True
        state.notes.append(
            f"note: this session has {len(pages)} of {cap} pages open and is at "
            "the limit - opening more will start closing the oldest pages "
            "automatically. Close the ones you no longer need yourself ("
            "`await page.close()`) if you want to choose which stay."
        )


async def _settle(page: Any) -> None:
    """Let a page's own verification settle before the model code runs.

    The served browser resolves it in the background (BROWSER_WS_AUTOSOLVE);
    `goto` just waits for the token (or for there being no widget) so model
    code never has to know a verification exists. Bounded: verification
    widgets that never settle still return to the model after SETTLE_TIMEOUT_S.
    The widget hint is swept across every frame once at goto-return: the
    Turnstile script renders its input asynchronously after `load`, so the
    input may not be in the frame's DOM yet, but the declaring elements (the
    `cf-turnstile` container or the challenges script) are present from HTML
    parse - explicit-rendering SPAs that inject the script after `load` are
    the documented ceiling (the model's next click waits them out anyway).
    """
    import time as _time

    frame = await _widget_frame(page)
    if frame is None:
        return
    deadline = _time.monotonic() + SETTLE_TIMEOUT_S
    while _time.monotonic() < deadline:
        try:
            if await frame.evaluate(_TOKEN_EXPR):
                return
        except Exception:  # noqa: BLE001 - the page navigated mid-settle
            return
        await asyncio.sleep(1.0)


_WIDGET_HINT_EXPR = (
    "!!(document.querySelector('[name=cf-turnstile-response]')"
    " || document.querySelector('.cf-turnstile')"
    " || document.querySelector('script[src*=\"challenges.cloudflare\"]'))"
)
_TOKEN_EXPR = (
    "document.querySelector('[name=cf-turnstile-response]')?.value || ''"
)


async def _widget_frame(page: Any) -> Any:
    """The frame that declares a Turnstile widget, or None.

    Sweeps every frame once: the widget may live in an embedded form frame,
    not the top document. Playwright evaluates cross-origin frames directly.
    """
    for frame in page.frames:
        try:
            if await frame.evaluate(_WIDGET_HINT_EXPR):
                return frame
        except Exception:  # noqa: BLE001, S112 - a detached frame answers nothing
            continue
    return None


def _run(action, key, max_pages, timeout_s):
    # A fresh asyncio.run() per cell would close Playwright's loop after the first call.
    global _byparr_session
    if "_byparr_session" not in globals():
        _byparr_session = asyncio.new_event_loop(), _Session(key)
    loop, state = _byparr_session
    if state.key != key:
        loop.run_until_complete(state.release())
        state = _Session(key)
        _byparr_session = loop, state
    state.max_pages = max_pages

    async def run_once():
        if await state.connect():
            print(RECONNECT_NOTE)
        try:
            return await action(state.browser, state.context, state.page, **_namespace(state))
        finally:
            for note in state.notes:
                print(note)
            state.notes.clear()

    return loop.run_until_complete(asyncio.wait_for(run_once(), timeout_s))
