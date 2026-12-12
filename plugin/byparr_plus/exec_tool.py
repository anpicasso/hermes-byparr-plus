"""`byparr_exec`: run model-written Python against the browser of a ByparrPlus instance.

The code runs as the body of an async function inside a persistent background
event loop, with Playwright objects pre-imported (`browser`, `context`, `page`)
plus small helpers (`goto`, `click`, `fill`, `press`, `snapshot`, `evaluate`,
`screenshot`, `cookies`, `tabs`, `new_tab`, `wait_for`, `back`). Anything the
helpers do not cover is written directly against the raw Playwright API.

The WebSocket connection is opened lazily (waking the server with
`GET /ws_endpoint`) and reused across calls; if the server closed it (idle
sweep or restart), the next call reconnects — and says so in its output, since
the fresh browser has none of the earlier session's cookies or tabs. Calls are
serialized through one lock (there is one shared page), a tool timeout cancels
its coroutine, and state lives in the loop thread.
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

RECONNECT_NOTE = (
    "note: fresh browser session — the connection was (re)established, so "
    "cookies and tabs from earlier byparr_exec calls are gone."
)


class _Loop:
    """One background asyncio loop owning the Playwright connection and state."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._loop_lock = threading.Lock()
        self._call_lock = threading.Lock()  # one shared page: one call at a time
        self.browser: Any = None
        self.context: Any = None
        self.page: Any = None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._loop_lock:
            if self._loop is None:
                self._loop = asyncio.new_event_loop()
                self._thread = threading.Thread(
                    target=self._loop.run_forever, daemon=True, name="byparr-exec-loop"
                )
                self._thread.start()
            return self._loop

    def run(self, coro: Any, timeout_s: float) -> Any:
        """Run one coroutine to completion, serialized; cancel it on timeout."""
        loop = self._ensure_loop()
        with self._call_lock:
            future = asyncio.run_coroutine_threadsafe(coro, loop)
            try:
                return future.result(timeout=timeout_s)
            except concurrent.futures.TimeoutError:
                future.cancel()  # stop the run before the next call can overlap it
                raise TimeoutError(
                    f"byparr_exec exceeded {timeout_s:g}s; the run was cancelled"
                ) from None

    async def connect(self, server_url: str) -> bool:
        """Connect (or reconnect) to the server's WebSocket browser.

        Returns True when a fresh session was created — its state is empty.
        """
        from playwright.async_api import async_playwright

        if self.browser is not None and self.browser.is_connected():
            if self.page is None or self.page.is_closed():
                self.page = await self.context.new_page()
            return False
        wake.ensure_ws(server_url)          # wakes the browser on first use
        endpoint = await _ws_endpoint(server_url)
        pw = await async_playwright().start()
        self.browser = await pw.firefox.connect(endpoint, timeout=DEFAULT_TIMEOUT_MS)
        self.context = self.browser.contexts[0] if self.browser.contexts else await self.browser.new_context()
        pages = self.context.pages
        self.page = pages[0] if pages else await self.context.new_page()
        return True


_LOOP = _Loop()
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


def _namespace() -> dict[str, Any]:
    """The helpers the model code sees; all async, all bound to the loop state."""
    state = _LOOP

    async def goto(url: str, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> str:
        response = await state.page.goto(url, timeout=timeout_ms)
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
        await page.goto(url)
        state.page = page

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


def _body(code: str) -> str:
    """Wrap the model's code as the body of one async function."""
    indented = "\n".join("    " + line for line in code.splitlines())
    return f"async def __byparr_body__():\n{indented}\n"


def byparr_exec(args: dict[str, Any]) -> str:
    """Run one code block; return a JSON string (Hermes's tool result contract)."""
    code = str(args.get("code") or "").strip()
    if not code:
        return json.dumps({"error": "code is required"})
    timeout_s = float(args.get("timeout_s") or DEFAULT_TOOL_TIMEOUT_S)

    async def _one() -> dict[str, Any]:
        fresh = await _LOOP.connect(_server_url())
        fresh_ns = _namespace()
        fresh_ns["page"] = _LOOP.page
        fresh_ns["context"] = _LOOP.context
        fresh_ns["browser"] = _LOOP.browser
        fresh_ns["asyncio"] = asyncio
        captured: list[str] = [RECONNECT_NOTE] if fresh else []

        def _print(*values: object) -> None:
            captured.append(" ".join(str(v) for v in values))

        fresh_ns["print"] = _print
        exec(_body(code), fresh_ns)  # noqa: S102 - model-written code, same trust as browser_exec
        result = await fresh_ns["__byparr_body__"]()
        return {"output": "\n".join(captured), "result": result}

    try:
        return json.dumps(_LOOP.run(_one(), timeout_s))
    except Exception as exc:  # noqa: BLE001 - the tool reports, never raises
        return json.dumps({
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=8),
        })
