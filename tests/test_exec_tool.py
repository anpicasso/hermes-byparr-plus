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


def _fake_state(monkeypatch):
    class FakePage:
        url = "https://example.test/"

        @property
        def first(self):
            return self

        async def goto(self, url, timeout=None):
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

    monkeypatch.setattr(exec_tool._LOOP, "browser", FakeBrowser())
    monkeypatch.setattr(exec_tool._LOOP, "context", FakeContext())
    monkeypatch.setattr(exec_tool._LOOP, "page", FakePage())
    return exec_tool._namespace()


def test_exec_namespace_has_helpers_and_raw_objects(monkeypatch):
    namespace = _fake_state(monkeypatch)

    expected = {
        "goto", "back", "click", "fill", "press", "snapshot", "evaluate",
        "screenshot", "cookies", "tabs", "new_tab", "wait_for",
    }
    assert expected <= set(namespace)
    for name in ("back", "snapshot", "cookies", "tabs"):
        coroutine = namespace[name]()
        assert asyncio.iscoroutine(coroutine)
        coroutine.close()


def test_exec_helpers_run_against_the_loop_state(monkeypatch):
    namespace = _fake_state(monkeypatch)

    async def run_all():
        assert await namespace["goto"]("https://example.test/") == "200 https://example.test/"
        assert await namespace["snapshot"]() == "- heading \"Example\""
        assert await namespace["evaluate"]("1+1") == 2
        await namespace["click"]("#go")
        await namespace["back"]()

    asyncio.run(run_all())


def test_exec_reports_code_errors_instead_of_raising(monkeypatch):
    async def fail_connect(url):
        raise RuntimeError("solver down")

    monkeypatch.setattr(exec_tool._LOOP, "connect", fail_connect)
    out = json.loads(exec_tool.byparr_exec({"code": "await goto('https://x.test')"}))
    assert out["error"].startswith("RuntimeError: solver down")
    assert "traceback" in out


def test_exec_requires_code():
    assert json.loads(exec_tool.byparr_exec({})) == {"error": "code is required"}


def test_exec_result_is_a_json_string_for_hermes(monkeypatch):
    # Hermes's tool contract accepts strings or the multimodal envelope only
    # (tools/registry.py _normalize_handler_result): a dict lands as an error.
    class FakeLoop:
        browser = None
        context = None
        page = None

        async def connect(self, url):
            return None

        def run(self, coro, timeout_s):
            async def _wrap():
                return await coro

            return asyncio.run(_wrap())

    monkeypatch.setattr(exec_tool, "_LOOP", FakeLoop())
    monkeypatch.setattr(exec_tool, "_solver_url", lambda: "http://s")
    out = exec_tool.byparr_exec({"code": "return {'anything': True}"})
    assert isinstance(out, str)
    assert json.loads(out)["result"] == {"anything": True}


def test_exec_output_capture_and_result(monkeypatch):
    executed = {}

    class FakeLoop:
        browser = None
        context = None
        page = None

        async def connect(self, url):
            executed["url"] = url
            return None

        def run(self, coro, timeout_s):
            executed["timeout"] = timeout_s

            async def _wrap():
                return await coro

            return asyncio.run(_wrap())

    monkeypatch.setattr(exec_tool, "_LOOP", FakeLoop())
    monkeypatch.setattr(exec_tool, "_solver_url", lambda: "http://127.0.0.1:8191")
    monkeypatch.setattr(exec_tool, "_namespace", lambda: {})
    out = exec_tool.byparr_exec({"code": "print('hi')\nprint(40 + 2)\nreturn 44"})
    assert json.loads(out) == {"output": "hi\n42", "result": 44}
    assert executed == {"url": "http://127.0.0.1:8191", "timeout": 120.0}
