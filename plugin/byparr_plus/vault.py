"""A private ByparrPlus tab, never a connection to the Python execution kernel."""
import asyncio
import json
import os
import re
from concurrent.futures import Future
from contextlib import suppress
from contextvars import ContextVar
from threading import Lock, Thread
from urllib.parse import urlsplit

from agent.browser_page_backend import BrowserPageBackend
from utils.url_safety import is_safe_url

from .transport import connect


def origin(url):
    if not isinstance(url, str) or len(url) > 8192 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise ValueError
    parts = urlsplit(url)
    if parts.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+", parts.netloc):
        raise ValueError
    return "https://" + parts.netloc


def check_debug():
    # Playwright can log the entire wire protocol, including the fill expression.
    if any(k in os.environ for k in ("DEBUGP", "DEBUG", "PWDEBUG", "PWDEBUGIMPL", "NODE_DEBUG", "PYTHONASYNCIODEBUG")):
        raise RuntimeError("Disable Playwright debugging")


class Tab:
    """One browser connection and event loop per task, even across Hermes worker threads."""
    def __init__(self, url):
        self.url = url
        self.origin = origin(url)
        self.token = object()
        self.ready = Future()
        self.closed = False
        self.live = False
        self.thread = Thread(target=self._run, daemon=True, name="byparr-plus")

    def _run(self):
        try:
            asyncio.run(self._serve())
        except Exception:
            if not self.ready.done():
                self.ready.set_exception(ConnectionError("Cannot open ByparrPlus page"))
        finally:
            self.live = False

    async def _serve(self):
        from playwright.async_api import async_playwright

        self.loop = asyncio.get_running_loop()
        self.stop = asyncio.Event()
        self.lock = asyncio.Lock()
        if self.closed:
            raise RuntimeError
        async with async_playwright() as pw:
            browser = await connect(pw)
            try:
                if self.closed or browser.contexts:
                    raise RuntimeError("Expected an isolated ByparrPlus connection")
                self.page = await browser.new_page(accept_downloads=False, service_workers="block")
                self.page.on("framenavigated", self._navigated)
                self.page.on("close", lambda _: self.stop.set())
                self.page.on("crash", lambda _: self.stop.set())
                browser.on("disconnected", lambda _: self.stop.set())
                await self.page.goto(self.url, wait_until="domcontentloaded", timeout=30000)
                if self.closed or self.stop.is_set():
                    raise ValueError
                self.live = True
                self.ready.set_result(None)
                await asyncio.wait_for(self.stop.wait(), 900)  # Bound orphaned tabs if a turn hook is missed.
            finally:
                self.live = False
                await browser.close()

    def _navigated(self, frame):
        if frame == self.page.main_frame:
            self.token = object()  # A Vault inspection belongs to one document only.

    def call(self, method, *args):
        async def run():
            async with asyncio.timeout(12), self.lock:
                if not self.live:
                    raise RuntimeError
                return await method(*args)

        self.ready.result(timeout=100)
        if not self.live:
            raise RuntimeError
        job = asyncio.run_coroutine_threadsafe(run(), self.loop)
        try:
            return job.result(timeout=15)
        except TimeoutError:
            job.cancel()
            self.close()
            raise

    def close(self):
        self.closed = True
        self.live = False
        if hasattr(self, "stop"):
            with suppress(RuntimeError):  # The browser may already have disconnected.
                self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(timeout=5)

    async def controls(self, action, text):
        page = self.page
        current = origin(page.url)
        if action == "follow":
            # Bind only to the exact landing origin. Never replay a callback URL.
            if current == self.origin or text != current:
                return {"error": "No matching redirect. Check status before continuing."}
            self.origin = current
            self.token = object()
        elif current != self.origin:
            return {"redirect_origin": current}
        if action == "goto":
            if origin(text) != self.origin:
                return {"error": "Close the protected tab before switching origins"}
            await page.goto(text, wait_until="domcontentloaded", timeout=10000)
        elif action == "click":
            button = page.get_by_role("button", name=text, exact=True)
            link = page.get_by_role("link", name=text, exact=True)
            # Do not let locator retries pick up a button in a different document.
            token = self.token
            control = await button.or_(link).element_handle(timeout=5000)
            if token is not self.token or origin(page.url) != self.origin:
                raise RuntimeError
            await control.click(timeout=5000)
        current = origin(page.url)
        if current != self.origin:
            return {"redirect_origin": current}
        status = {"origin": self.origin,
                  "password_visible": await page.locator('input[type=password]:visible').count() > 0,
                  "otp_visible": await page.locator('input[autocomplete=one-time-code]:visible').count() > 0,
                  "captcha_widget_visible": await page.locator(
                      'iframe[src*="/recaptcha/"][src*="/anchor"]:visible, .recaptcha-widget iframe:visible'
                  ).count() > 0,
                  "captcha_error_visible": await page.locator(
                      '.recaptcha-error:visible, .captcha-error:visible'
                  ).filter(has_text=re.compile(r"\S")).count() > 0}
        if action == "snapshot":
            # Keep the origin check and read in one JS turn. Never request field values or markup.
            status["text"] = await self.evaluate("""(() => {
                const body = document.body;
                if (!body || !body.checkVisibility()) return '';
                if (body.querySelector('input[type=password], [autocomplete=one-time-code], [autocomplete^=cc-]')) {
                    return Array.from(body.querySelectorAll('button, a, [role=button]'))
                        .filter(e => e.checkVisibility()).map(e => {
                            // Undo CSS casing for exact clicks, never include extra hidden text.
                            const shown = (e.innerText || '').trim(), label = e.textContent.trim();
                            return shown.toLowerCase() === label.toLowerCase() ? label : shown;
                        }).join('\\n');
                }
                return body.innerText;
            })()""", self.token)
        if not self.live or origin(page.url) != self.origin:
            raise RuntimeError
        return status

    async def evaluate(self, expression, token):
        check_debug()
        if token is not self.token or origin(self.page.url) != self.origin:
            raise RuntimeError
        # Re-check the private tab's origin in the same JS turn, not just via page.url.
        guarded = (f"(() => {{ if (window.location.origin !== {json.dumps(self.origin)}) "
                   f"throw 0; return ({expression}); }})()")
        return await self.page.evaluate(guarded)


class ByparrPages(BrowserPageBackend):
    name = "byparr-plus"

    def __init__(self, redact):
        self.redact = redact
        self.stopped = False
        self.tabs = {}
        self.lock = Lock()
        self.checked = ContextVar("byparr_checked", default=None)

    def owns(self, task_id):
        # Keep code disabled even while a protected page is starting or disconnected.
        return isinstance(task_id, str) and task_id in self.tabs

    def has_page(self, task_id):
        tab = self.tabs.get(task_id)
        return tab is not None and tab.live

    def evaluate(self, task_id, expression, *, secret):
        tab = self.tabs.get(task_id)
        if not tab or not tab.live:
            raise RuntimeError("Private tab unavailable or replaced")
        token = self.checked.get() if secret else tab.token
        try:
            result = tab.call(tab.evaluate, expression, token)
            if not secret:
                self.checked.set(token)
            return result
        except Exception:
            raise RuntimeError("Private page evaluation failed") from None

    def close(self, task_id=None, *, expected=None, **_):
        with self.lock:
            if expected is not None and self.tabs.get(task_id) is not expected:
                return
            tab = self.tabs.pop(task_id, None)
        if tab:
            tab.close()

    def shutdown(self):
        with self.lock:
            self.stopped = True
            tasks = list(self.tabs)
        for task_id in tasks:
            self.close(task_id)

    def handle(self, args, task_id=None, **_):
        if not isinstance(task_id, str) or not task_id or task_id == "default":
            return json.dumps({"error": "A dedicated task ID is required"})
        if not isinstance(args, dict):
            return json.dumps({"error": "Invalid page arguments"})
        action = args.get("vault_action")
        if "code" in args:
            return json.dumps({"error": "Use vault_action without Python. Close the protected tab before using code."})
        required = {"vault_action"}
        if action in ("goto", "follow"):
            required.add("url")
        elif action == "click":
            required.add("text")
        text = args.get("text", "")
        if (action not in ("goto", "follow", "click", "status", "snapshot", "close") or args.keys() != required
                or (action == "click" and (not isinstance(text, str) or not text.strip() or len(text) > 128))):
            return json.dumps({"error": "Invalid vault_action or arguments"})
        if action == "close":
            self.close(task_id)
            return json.dumps({"closed": True})
        if action in ("goto", "follow"):
            try:
                check_debug()
                text = args["url"]
                target = origin(text)
            except (ValueError, RuntimeError):
                return json.dumps({"error": "Use HTTPS without credentials, ports or debugging"})
            if not is_safe_url(target):
                return json.dumps({"error": "URL blocked by Hermes network policy"})
        if action == "goto":
            with self.lock:
                if self.stopped:
                    return json.dumps({"error": "ByparrPlus backend has shut down"})
                tab = self.tabs.get(task_id)
                if tab is None:
                    tab = self.tabs[task_id] = Tab(text)
                    tab.thread.start()
                    action = "open"  # Initial navigation is part of startup.
        else:
            tab = self.tabs.get(task_id)
        if not tab:
            return json.dumps({"error": "Start with vault_action=goto"})
        try:
            result = tab.call(tab.controls, action, text)
            if "text" in result:
                # Scrub full text in the calling profile before truncating or escaping it.
                result["text"] = self.redact(result["text"], force=True)[:20000]
            return json.dumps(result)
        except Exception:
            if action == "open":
                self.close(task_id, expected=tab)
            return json.dumps({"error": "Protected page action failed. Check status before retrying; do not fill on failure."})
