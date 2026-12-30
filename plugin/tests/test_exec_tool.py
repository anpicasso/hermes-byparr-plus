"""Contract tests for byparr_exec and the updated pointer — no live browser."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from byparr_plus import browser, exec_tool, middleware
from byparr_plus.config import Settings


def test_nudge_points_at_byparr_exec_neutrally():
    assert "byparr_exec" in middleware.TRY_BYPARR
    for word in ("captcha", "cloudflare", "challenge", "solver", "bypass", "blocked",
                 "cdp", "translate"):
        assert word not in middleware.TRY_BYPARR.lower()


def test_delegate_without_host_execution_or_nested_tools():
    calls = []
    denial = json.dumps({"status": "error", "error": "denied", "user_summary": "not approved"})

    def deny(name, args, **kwargs):
        calls.append((name, args, kwargs))
        return denial

    code = "raise AssertionError('must never run in the plugin')"
    result = exec_tool.byparr_exec(SimpleNamespace(dispatch_tool=deny), Settings(), {"code": code},
                                   session_id="agent-a", task_id="task", conversation_id="chat")
    assert result == denial
    [(name, args, kwargs)] = calls
    assert name == "execute_code" and code in args["code"]
    assert kwargs == {"task_id": "task", "session_id": "agent-a", "conversation_id": "chat", "enabled_tools": []}


def test_invalid_arguments_never_dispatch():
    for args in ({}, {"code": 1}, {"code": " "}, {"code": "pass", "timeout_s": -1},
                 {"code": "pass", "timeout_s": "1"}, {"code": "pass", "timeout_s": float("nan")}):
        assert "error" in json.loads(exec_tool.byparr_exec(None, Settings(), args, session_id="a"))
    assert "error" in json.loads(exec_tool.byparr_exec(None, Settings(), {"code": "pass"}))


def test_server_credentials_not_sent_to_approval_or_kernel(monkeypatch):
    monkeypatch.setenv("BYPARR_PLUS_URL", "http://name:password@localhost")
    result = exec_tool.byparr_exec(None, Settings(), {"code": "pass"}, session_id="a")
    assert "error" in json.loads(result) and "password" not in result


def test_result_keeps_hermes_metadata_and_separates_print_from_return():
    reply = {"status": "success", "kernel": {"reused": True}, "output": "hello\n" + exec_tool._RESULT + '[1, 2]\n'}
    out = json.loads(exec_tool._result(json.dumps(reply)))
    assert out == {**reply, "output": "hello", "result": [1, 2]}
    reply.update(stdout_truncated=True, output=exec_tool._RESULT + '[1, ...')
    assert json.loads(exec_tool._result(json.dumps(reply))) == reply


def test_proxy_argument_validates_before_dispatch():
    calls = []

    def accept(name, args, **kwargs):
        calls.append(args["code"])
        return json.dumps({"status": "success", "output": ""})

    result = exec_tool.byparr_exec(SimpleNamespace(dispatch_tool=accept), Settings(),
                                   {"code": "pass", "proxy": "socks5://nord-proxy:8888"}, session_id="a")
    assert "error" not in json.loads(result)
    assert "('a', 'http://127.0.0.1:8191', 'socks5://nord-proxy:8888')" in calls[0]

    for bad in ("ftp://x", "http://user:pass@p", "socks5://p?x", "notaurl"):
        result = exec_tool.byparr_exec(SimpleNamespace(dispatch_tool=accept), Settings(),
                                       {"code": "pass", "proxy": bad}, session_id="a")
        assert "error" in json.loads(result) and "socks5" in json.loads(result)["error"]
    assert len(calls) == 1  # invalid proxies never reach the kernel


def test_config_proxy_is_the_default_and_env_wins(monkeypatch):
    ctx = SimpleNamespace(get_config=lambda key, default: "http://tailscale-proxy:1055" if key == "proxy" else default)
    assert Settings(ctx).proxy() == "http://tailscale-proxy:1055"
    monkeypatch.setenv("BYPARR_PROXY_URL", "socks5://nord-proxy:8888")
    assert Settings(ctx).proxy() == "socks5://nord-proxy:8888"
    calls = []

    def accept(name, args, **kwargs):
        calls.append(args["code"])
        return json.dumps({"status": "success", "output": ""})

    monkeypatch.delenv("BYPARR_PROXY_URL")
    result = exec_tool.byparr_exec(SimpleNamespace(dispatch_tool=accept), Settings(ctx),
                                   {"code": "pass"}, session_id="a")
    assert "error" not in json.loads(result)
    assert "'http://tailscale-proxy:1055'" in calls[0]


def test_screenshot_only_writes_fresh_backend_files(tmp_path, monkeypatch):
    state = _fake_session_state()
    monkeypatch.setattr(browser.tempfile, "tempdir", str(tmp_path))

    async def capture(*, type):
        return type.encode()

    state.page.screenshot = capture
    screenshot = browser._namespace(state)["screenshot"]
    for path in ("../escape.png", "/tmp/example.png", r"C:\tmp\file.png", "a/b.png", "code.py"):
        with pytest.raises(ValueError):
            asyncio.run(screenshot(path))
    assert not list(tmp_path.iterdir())
    first, second = (Path(asyncio.run(screenshot("picture.jpg"))) for _ in range(2))
    assert first != second and first.parent.parent == second.parent.parent == tmp_path
    assert first.read_bytes() == second.read_bytes() == b"jpeg"


def _fake_session_state():
    class FakePage:
        url = "https://example.test/"
        frames = ()

        @property
        def first(self):
            return self

        async def goto(self, url, timeout=None, wait_until=None):
            return type("R", (), {"status": 200, "url": url})()

        async def go_back(self):
            return None

        def locator(self, selector):
            return self

        async def click(self, timeout=None):
            return None

        async def fill(self, text, timeout=None):
            return None

        async def wait_for(self, timeout=None):
            return None

        async def aria_snapshot(self):
            return "- heading \"Example\""

        async def evaluate(self, js):
            return 2

    class FakeContext:
        pages = ()

        async def cookies(self):
            return []

    class FakeBrowser:
        contexts = ()

    state = browser._Session(("test", "http://localhost"))
    state.browser, state.context, state.page = FakeBrowser(), FakeContext(), FakePage()
    return state


def test_exec_namespace_has_helpers_and_raw_objects():
    namespace = browser._namespace(_fake_session_state())

    expected = {
        "goto", "back", "click", "fill", "press", "snapshot", "evaluate",
        "screenshot", "cookies", "tabs", "new_tab", "wait_for",
    }
    assert expected <= set(namespace)
    for name in ("back", "snapshot", "cookies", "tabs"):
        coroutine = namespace[name]()
        assert asyncio.iscoroutine(coroutine)
        coroutine.close()


def test_exec_helpers_run_against_the_session_state():
    namespace = browser._namespace(_fake_session_state())

    async def run_all():
        assert await namespace["goto"]("https://example.test/") == "200 https://example.test/"
        assert await namespace["snapshot"]() == "- heading \"Example\""
        assert await namespace["evaluate"]("1+1") == 2
        await namespace["click"]("#go")
        await namespace["back"]()

    asyncio.run(run_all())


def test_goto_settles_a_verification_widget(monkeypatch):
    """`goto` waits for the page's own verification token before returning."""
    state = _fake_session_state()
    token = ["", "tok"]  # empty first, lands after the watcher solves it

    class FakeFrame:
        async def evaluate(self, js):
            if "cf-turnstile-response" in js and "value" in js:
                return token.pop(0)  # empty first, lands after the click
            return True  # the hint: the page declares a widget

    class FakePage:
        frames = (FakeFrame(),)

        async def goto(self, url, timeout=None, wait_until=None):
            return type("R", (), {"status": 200, "url": url})()

    state.page = FakePage()

    async def fake_sleep(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    namespace = browser._namespace(state)

    async def run():
        return await namespace["goto"]("https://example.test/")

    assert asyncio.run(run()) == "200 https://example.test/"


def test_goto_returns_at_once_when_no_frame_declares_a_widget(monkeypatch):
    state = _fake_session_state()

    class FakeFrame:
        async def evaluate(self, js):
            return False  # no widget declared here

    class FakePage:
        frames = (FakeFrame(),)

        async def goto(self, url, timeout=None, wait_until=None):
            return type("R", (), {"status": 200, "url": url})()

    state.page = FakePage()

    async def fail_sleep(_s):
        raise AssertionError("must not wait when no frame declares a widget")

    monkeypatch.setattr(asyncio, "sleep", fail_sleep)
    namespace = browser._namespace(state)

    async def run():
        return await namespace["goto"]("https://example.test/")

    assert asyncio.run(run()) == "200 https://example.test/"


def test_goto_finds_the_widget_in_an_embedded_frame(monkeypatch):
    """The hint sweep covers child frames, not just the top document."""
    state = _fake_session_state()

    class MainFrame:
        async def evaluate(self, js):
            return False  # the form (and its widget) is embedded elsewhere

    class FormFrame:
        async def evaluate(self, js):
            return "tok"  # already settled by the time we look

    class FakePage:
        frames = (MainFrame(), FormFrame())

        async def goto(self, url, timeout=None, wait_until=None):
            return type("R", (), {"status": 200, "url": url})()

    state.page = FakePage()

    async def fail_sleep(_s):
        raise AssertionError("the token was already there")

    monkeypatch.setattr(asyncio, "sleep", fail_sleep)
    namespace = browser._namespace(state)

    async def run():
        return await namespace["goto"]("https://example.test/")

    assert asyncio.run(run()) == "200 https://example.test/"


def test_new_tab_trims_old_pages_beyond_the_cap(monkeypatch):
    """`new_tab` closes the session's oldest pages past the cap, never the active one."""
    state = _fake_session_state()

    ctx_ref = []

    class TrimPage:
        def __init__(self, url):
            self.url = url
            self.closed = False

        async def close(self):
            self.closed = True
            ctx_ref[0].pages.remove(self)  # real playwright does this too

    old = [TrimPage(f"https://old{i}.test/") for i in range(7)]
    new = TrimPage("https://new.test/")

    class FakeContext:
        def __init__(self):
            self.pages = list(old)
            ctx_ref.append(self)

        async def new_page(self):
            self.pages.append(new)
            return new

    async def fake_goto(url, timeout=None, wait_until=None):
        return None

    async def fake_settle(page):
        return None

    new.goto = fake_goto
    state.context = FakeContext()
    state.page = old[-1]
    monkeypatch.setattr(browser, "_settle", fake_settle)
    namespace = browser._namespace(state)

    async def run():
        await namespace["new_tab"]("https://new.test/")

    asyncio.run(run())

    assert state.page is new  # the active page survives
    assert len(state.context.pages) <= 5
    assert state.notes and "reached the 5-page limit" in state.notes[0]
    assert "await page.close()" in state.notes[0]
    assert all(not p.closed for p in state.context.pages)


def test_new_tab_warns_at_the_limit_once(monkeypatch):
    """At the cap without closing anything, one note says the oldest pages will go."""
    state = _fake_session_state()

    class KeepPage:
        url = "https://keep.test/"

        async def goto(self, url, timeout=None, wait_until=None):
            return None

        async def close(self):
            raise AssertionError("nothing should close at exactly the cap")

    pages = [KeepPage() for _ in range(4)]

    class FakeContext:
        def __init__(self):
            self.pages = list(pages)

        async def new_page(self):
            page = KeepPage()
            self.pages.append(page)
            return page

    async def fake_settle(page):
        return None

    state.context = FakeContext()
    state.page = pages[-1]
    monkeypatch.setattr(browser, "_settle", fake_settle)
    namespace = browser._namespace(state)

    async def run():
        await namespace["new_tab"]("https://last.test/")

    asyncio.run(run())

    assert len(state.context.pages) == 5  # exactly at the cap, nothing closed
    assert len(state.notes) == 1
    assert "at the limit" in state.notes[0] and "oldest pages" in state.notes[0]
