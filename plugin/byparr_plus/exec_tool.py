"""`byparr_exec`: run model-written Python against the browser of a ByparrPlus instance.

The code runs as the body of an async function inside one persistent background
event loop, with Playwright objects pre-imported (`browser`, `context`, `page`)
plus small helpers (`goto`, `click`, `fill`, `press`, `snapshot`, `evaluate`,
`screenshot`, `cookies`, `tabs`, `new_tab`, `wait_for`, `back`). Anything the
helpers do not cover is written directly against the raw Playwright API.

**One browsing session per agent.** Hermes injects the calling agent's
`session_id` into tool handlers that declare it, and this tool keys its state on
it: each session opens its own WebSocket connection (its own browser context —
own cookies, own tabs) and holds it for the conversation. Two agents in the same
gateway therefore never share or grab each other's page; different sessions run
truly in parallel (one lock per session). A session's state is released by the
`on_session_end` hook.

The connection is opened lazily (waking the server with `GET /ws_endpoint`) and
reused across the session's calls; if the server closed it (idle sweep or
restart), the next call reconnects — and says so in its output, since the fresh
context has none of the earlier cookies or tabs. Calls within one session are
serialized; a tool timeout cancels that call's coroutine.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import threading
import traceback
from typing import Any

from . import wake

DEFAULT_TIMEOUT_MS = 60_000
DEFAULT_TOOL_TIMEOUT_S = 180.0  # covers a 90s wake + a 60s connect, then some work
SETTLE_TIMEOUT_S = 45.0        # `goto` waits this long for a page's own verification
                               # to settle (the served browser handles it); pages
                               # without one return in two evaluates
DEFAULT_MAX_PAGES = 5          # pages a session keeps (config: max_pages_per_session);
                               # older ones are closed (never the active one) with
                               # a note in the output

RECONNECT_NOTE = (
    "note: fresh browser session — the connection was (re)established, so "
    "cookies and tabs from earlier byparr_exec calls are gone."
)


class _Session:
    """One agent's browsing session: its own WS connection, context and page."""

    def __init__(self) -> None:
        self.lock = threading.Lock()  # one shared page within the session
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

    async def connect(self, server_url: str) -> bool:
        """Connect (or reconnect); True when a fresh context was created."""
        from playwright.async_api import async_playwright

        if self.browser is not None and self.browser.is_connected():
            if self.page is None or self.page.is_closed():
                self.page = await self.context.new_page()
            return False
        old_browser, old_pw = self.browser, self.playwright
        self._reset()
        wake.ensure_ws(server_url)          # wakes the browser on first use
        endpoint = await _ws_endpoint(server_url)
        for stale in (old_browser, old_pw):
            if stale is None:
                continue
            try:
                await stale.close()
            except Exception:  # noqa: BLE001 - a dead connection is already gone
                pass
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.firefox.connect(endpoint, timeout=DEFAULT_TIMEOUT_MS)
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
            except Exception:  # noqa: BLE001 - a dead connection is already gone
                pass


_SESSIONS: dict[str, _Session] = {}
_SESSIONS_LOCK = threading.Lock()


def get_session(key: str) -> _Session:
    with _SESSIONS_LOCK:
        state = _SESSIONS.get(key)
        if state is None:
            state = _SESSIONS[key] = _Session()
        return state


def close_session(key: str) -> None:
    """Drop one session's connection (the `on_session_end` hook's cleanup)."""
    with _SESSIONS_LOCK:
        state = _SESSIONS.pop(key, None)
    if state is not None:
        _run(state, state.release(), timeout_s=30.0)


def release_session(**kwargs: Any) -> None:
    """`on_session_end` handler: release the ending session's browser state."""
    key = str(kwargs.get("session_id") or "").strip()
    if key:
        close_session(key)


_LOOP: asyncio.AbstractEventLoop | None = None
_LOOP_LOCK = threading.Lock()
_LOOP_THREAD: threading.Thread | None = None


def _ensure_loop() -> asyncio.AbstractEventLoop:
    global _LOOP, _LOOP_THREAD
    with _LOOP_LOCK:
        if _LOOP is None:
            _LOOP = asyncio.new_event_loop()
            _LOOP_THREAD = threading.Thread(
                target=_LOOP.run_forever, daemon=True, name="byparr-exec-loop"
            )
            _LOOP_THREAD.start()
        return _LOOP


def _run(state: _Session, coro: Any, timeout_s: float) -> Any:
    """Run one coroutine on the background loop, serialized per session."""
    loop = _ensure_loop()
    with state.lock:
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            return future.result(timeout=timeout_s)
        except concurrent.futures.TimeoutError:
            future.cancel()  # stop the run before the next call can overlap it
            raise TimeoutError(
                f"byparr_exec exceeded {timeout_s:g}s; the run was cancelled"
            ) from None


_settings: Any = None


def configure(settings: Any) -> None:
    """Share the middleware's plugin settings instead of building a second one."""
    global _settings
    _settings = settings


def _server_url() -> str:
    from .config import Settings

    return (_settings or Settings()).server_url()


async def _ws_endpoint(server_url: str) -> str:
    import urllib.request

    with urllib.request.urlopen(
        server_url.rstrip("/") + "/ws_endpoint", timeout=90
    ) as resp:
        return json.loads(resp.read().decode("utf-8"))["wsEndpoint"]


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
        target = path or "byparr_screenshot.png"
        await state.page.screenshot(path=target)
        return target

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
    from .config import Settings

    cap = max(
        1,
        ((_settings or Settings()).int_key("max_pages_per_session"))
        or DEFAULT_MAX_PAGES,
    )
    try:
        pages = list(state.context.pages)
    except Exception:  # noqa: BLE001 - a dead context has nothing to trim
        return
    others = [p for p in pages if p is not state.page]
    excess = others[: max(0, len(others) - (cap - 1))]
    closed: list[str] = []
    for page in excess:
        try:
            closed.append(str(getattr(page, "url", "") or "?")[:60])
            await page.close()
        except Exception:  # noqa: BLE001 - an already-dead page is fine
            continue
    if closed:
        state.notes.append(
            f"note: you reached the {cap}-page limit for this session, so the "
            "oldest pages were closed (they are gone - their cookies and state "
            "went with them). If you want to choose which pages survive, close "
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
        except Exception:  # noqa: BLE001 - a detached frame answers nothing
            continue
    return None


def _body(code: str) -> str:
    """Wrap the model's code as the body of one async function."""
    indented = "\n".join("    " + line for line in code.splitlines())
    return f"async def __byparr_body__():\n{indented}\n"


def byparr_exec(args: dict[str, Any], session_id: str = "") -> str:
    """Run one code block; return a JSON string (Hermes's tool result contract).

    ``session_id`` arrives signature-inspected from Hermes's tool dispatcher
    (#68318): one browsing session per agent.
    """
    code = str(args.get("code") or "").strip()
    if not code:
        return json.dumps({"error": "code is required"})
    timeout_s = float(args.get("timeout_s") or DEFAULT_TOOL_TIMEOUT_S)
    state = get_session(str(session_id or "default"))

    async def _one() -> dict[str, Any]:
        fresh = await state.connect(_server_url())
        fresh_ns = _namespace(state)
        fresh_ns["page"] = state.page
        fresh_ns["context"] = state.context
        fresh_ns["browser"] = state.browser
        fresh_ns["asyncio"] = asyncio
        captured: list[str] = [RECONNECT_NOTE] if fresh else []

        def _print(*values: object) -> None:
            captured.append(" ".join(str(v) for v in values))

        fresh_ns["print"] = _print
        exec(_body(code), fresh_ns)  # noqa: S102 - model-written code, same trust as browser_exec
        result = await fresh_ns["__byparr_body__"]()
        if state.notes:
            captured.extend(state.notes)
            state.notes.clear()
        return {"output": "\n".join(captured), "result": result}

    try:
        return json.dumps(_run(state, _one(), timeout_s))
    except Exception as exc:  # noqa: BLE001 - the tool reports, never raises
        return json.dumps({
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=8),
        })
