"""Contract tests for byparr_exec and the updated pointer — no live browser."""
from __future__ import annotations

import asyncio
import json

from byparr_plus import exec_tool, middleware


def test_nudge_points_at_byparr_exec_neutrally():
    assert "byparr_exec" in middleware.TRY_BYPARR
    for word in ("captcha", "cloudflare", "challenge", "solver", "bypass", "blocked",
                 "cdp", "translate"):
        assert word not in middleware.TRY_BYPARR.lower()


def test_exec_wraps_code_as_an_async_body():
    body = exec_tool._body("x = 1\nresult = x")
    assert body == "async def __byparr_body__():\n    x = 1\n    result = x\n"


def _fake_session_state():
    class FakePage:
        url = "https://example.test/"
        frames = []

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
        pages = []

        async def cookies(self):
            return []

    class FakeBrowser:
        contexts = []

    state = exec_tool._Session()
    state.browser, state.context, state.page = FakeBrowser(), FakeContext(), FakePage()
    return state


def test_exec_namespace_has_helpers_and_raw_objects():
    namespace = exec_tool._namespace(_fake_session_state())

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
    namespace = exec_tool._namespace(_fake_session_state())

    async def run_all():
        assert await namespace["goto"]("https://example.test/") == "200 https://example.test/"
        assert await namespace["snapshot"]() == "- heading \"Example\""
        assert await namespace["evaluate"]("1+1") == 2
        await namespace["click"]("#go")
        await namespace["back"]()

    asyncio.run(run_all())


def test_exec_reports_code_errors_instead_of_raising(monkeypatch):
    async def fail_connect(self, url):
        raise RuntimeError("solver down")

    monkeypatch.setattr(exec_tool._Session, "connect", fail_connect)
    out = json.loads(exec_tool.byparr_exec({"code": "await goto('https://x.test')"}))
    assert out["error"].startswith("RuntimeError: solver down")
    assert "traceback" in out


def test_exec_requires_code():
    assert json.loads(exec_tool.byparr_exec({})) == {"error": "code is required"}


def test_exec_result_is_a_json_string_for_hermes(monkeypatch):
    # Hermes's tool contract accepts strings or the multimodal envelope only
    # (tools/registry.py _normalize_handler_result): a dict lands as an error.
    async def fake_connect(self, url):
        return False

    monkeypatch.setattr(exec_tool._Session, "connect", fake_connect)
    monkeypatch.setattr(exec_tool, "_namespace", lambda state: {})
    monkeypatch.setattr(exec_tool, "_server_url", lambda: "http://s")
    out = exec_tool.byparr_exec({"code": "return {'anything': True}"})
    assert isinstance(out, str)
    assert json.loads(out)["result"] == {"anything": True}


def test_exec_output_capture_and_result(monkeypatch):
    executed = {}

    async def fake_connect(self, url):
        executed["url"] = url
        return False

    real_run = exec_tool._run

    def fake_run(state, coro, timeout_s):
        executed["timeout"] = timeout_s

        async def _wrap():
            return await coro

        return asyncio.run(_wrap())

    monkeypatch.setattr(exec_tool._Session, "connect", fake_connect)
    monkeypatch.setattr(exec_tool, "_namespace", lambda state: {})
    monkeypatch.setattr(exec_tool, "_server_url", lambda: "http://127.0.0.1:8191")
    monkeypatch.setattr(exec_tool, "_run", fake_run)
    out = exec_tool.byparr_exec({"code": "print('hi')\nprint(40 + 2)\nreturn 44"})
    assert json.loads(out) == {"output": "hi\n42", "result": 44}
    assert executed == {"url": "http://127.0.0.1:8191", "timeout": 180.0}


def test_sessions_are_keyed_per_agent(monkeypatch):
    """Each session id owns its own state; sessions without one share 'default'."""
    calls: list[str] = []

    async def fake_connect(self, url):
        calls.append(id(self))
        return False

    monkeypatch.setattr(exec_tool._Session, "connect", fake_connect)
    monkeypatch.setattr(exec_tool, "_namespace", lambda state: {})
    exec_tool.byparr_exec({"code": "return 1"}, session_id="agent-a")
    exec_tool.byparr_exec({"code": "return 1"}, session_id="agent-b")
    exec_tool.byparr_exec({"code": "return 1"}, session_id="agent-a")

    assert len(calls) == 3  # a fresh call reuses its session's connection
    assert {"agent-a", "agent-b"} <= set(exec_tool._SESSIONS)
    assert exec_tool._SESSIONS["agent-a"] is not exec_tool._SESSIONS["agent-b"]


def test_release_session_drops_the_agents_state(monkeypatch):
    released: list[str] = []

    async def fake_release(self):
        released.append("released")

    monkeypatch.setattr(exec_tool._Session, "release", fake_release)
    exec_tool.byparr_exec({"code": "return 1"}, session_id="agent-a")
    assert "agent-a" in exec_tool._SESSIONS

    exec_tool.release_session(session_id="agent-a")
    assert "agent-a" not in exec_tool._SESSIONS
    assert released == ["released"]

    exec_tool.release_session(session_id="agent-a")  # gone: no-op, no error
    assert released == ["released"]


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
        frames = [FakeFrame()]

        async def goto(self, url, timeout=None, wait_until=None):
            return type("R", (), {"status": 200, "url": url})()

    state.page = FakePage()

    async def fake_sleep(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    namespace = exec_tool._namespace(state)

    async def run():
        return await namespace["goto"]("https://example.test/")

    assert asyncio.run(run()) == "200 https://example.test/"


def test_goto_returns_at_once_when_no_frame_declares_a_widget(monkeypatch):
    state = _fake_session_state()

    class FakeFrame:
        async def evaluate(self, js):
            return False  # no widget declared here

    class FakePage:
        frames = [FakeFrame()]

        async def goto(self, url, timeout=None, wait_until=None):
            return type("R", (), {"status": 200, "url": url})()

    state.page = FakePage()

    async def fail_sleep(_s):
        raise AssertionError("must not wait when no frame declares a widget")

    monkeypatch.setattr(asyncio, "sleep", fail_sleep)
    namespace = exec_tool._namespace(state)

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
        frames = [MainFrame(), FormFrame()]

        async def goto(self, url, timeout=None, wait_until=None):
            return type("R", (), {"status": 200, "url": url})()

    state.page = FakePage()

    async def fail_sleep(_s):
        raise AssertionError("the token was already there")

    monkeypatch.setattr(asyncio, "sleep", fail_sleep)
    namespace = exec_tool._namespace(state)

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
    monkeypatch.setattr(exec_tool, "_settle", fake_settle)
    namespace = exec_tool._namespace(state)

    async def run():
        await namespace["new_tab"]("https://new.test/")

    asyncio.run(run())

    closed = [p for p in state.context.pages if getattr(p, "closed", False)]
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
    monkeypatch.setattr(exec_tool, "_settle", fake_settle)
    namespace = exec_tool._namespace(state)

    async def run():
        await namespace["new_tab"]("https://last.test/")

    asyncio.run(run())

    assert len(state.context.pages) == 5  # exactly at the cap, nothing closed
    assert len(state.notes) == 1
    assert "at the limit" in state.notes[0] and "oldest pages" in state.notes[0]
