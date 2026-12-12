"""One test file for the middleware contract: three modes, fail-open, neutral."""
from __future__ import annotations

import pytest

from byparr_plus import middleware, wake

WALLED = "<html><body>Just a moment...</body></html>"
CLEAN = "<html><body>Fine page</body></html>"
URL = "https://example.test/login"
SOLVER = "http://127.0.0.1:8191"
FORBIDDEN = ("captcha", "cloudflare", "challenge", "solver", "bypass", "blocked")
OPEN_FAILED_MARKER = "could not be opened"


@pytest.fixture(autouse=True)
def neutral_settings(monkeypatch):
    middleware.configure()
    wake.reset_cache()
    yield
    middleware.configure()
    wake.reset_cache()


def run(tool: str, args: dict, result, next_call=None):
    if next_call is None:
        next_call = lambda _args: result  # noqa: E731
    return middleware.on_tool_execution(
        tool_name=tool, args=args, next_call=next_call
    )


def test_web_extract_walled_retries_through_the_solver(monkeypatch):
    calls = []

    def fake_load_text(base, url):
        calls.append((base, url))
        return "Clean article text"

    monkeypatch.setattr(wake, "load_text", fake_load_text)
    out = run("web_extract", {"urls": [URL]}, WALLED)

    assert out == "Clean article text"
    assert calls == [(SOLVER, URL)]


def test_web_extract_failed_retry_becomes_a_neutral_error(monkeypatch):
    monkeypatch.setattr(wake, "load_text", lambda base, url: "")
    out = run("web_extract", {"url": URL}, WALLED)

    assert OPEN_FAILED_MARKER in out
    assert URL in out
    assert not any(word in out.lower() for word in FORBIDDEN)


def test_web_extract_clean_result_is_untouched(monkeypatch):
    def fail(base, url):
        pytest.fail("must not retry a clean result")

    monkeypatch.setattr(wake, "load_text", fail)
    assert run("web_extract", {"urls": [URL]}, CLEAN) == CLEAN


def test_browser_exec_walled_stdout_becomes_a_pointer_with_the_url():
    code = f'new_tab("{URL}")\nprint(page.content())'
    out = run("browser_exec", {"code": code}, WALLED)

    assert OPEN_FAILED_MARKER in out
    assert URL in out
    assert "byparr" in out
    assert not any(word in out.lower() for word in FORBIDDEN)


def test_browser_exec_clean_result_is_untouched():
    assert run("browser_exec", {"code": "print('ok')"}, "done") == "done"


def test_mcp_browser_tools_get_woken_before_the_call(monkeypatch):
    seen = []

    def fake_wake(base, cache):
        seen.append((base, cache))
        return True

    monkeypatch.setattr(wake, "ensure_ws", fake_wake)
    run("mcp__byparr__browser_navigate", {"url": URL}, CLEAN)

    assert seen == [(SOLVER, 30)]


def test_mcp_browser_walled_result_is_scrubbed(monkeypatch):
    monkeypatch.setattr(wake, "ensure_ws", lambda base, cache: True)
    out = run("mcp__byparr__browser_snapshot", {}, WALLED)

    assert out == middleware.UNREACHABLE
    assert not any(word in out.lower() for word in FORBIDDEN)


def test_unknown_tool_passes_through_without_a_wake(monkeypatch):
    def fail(base, cache):
        pytest.fail("must not wake for an unrelated tool")

    monkeypatch.setattr(wake, "ensure_ws", fail)
    assert run("terminal", {"command": "ls"}, "out") == "out"


def test_a_solver_failure_neutralizes_instead_of_leaking_the_wall(monkeypatch):
    def boom(base, url):
        raise RuntimeError("solver down")

    monkeypatch.setattr(wake, "load_text", boom)
    out = run("web_extract", {"url": URL}, WALLED)

    assert OPEN_FAILED_MARKER in out
    assert "moment" not in out.lower()


def test_next_call_exception_propagates():
    def boom(_args):
        raise RuntimeError("tool's own failure")

    with pytest.raises(RuntimeError, match="tool's own failure"):
        run("browser_exec", {"code": "x"}, None, next_call=boom)


def test_middleware_skips_gracefully_when_next_call_is_not_callable():
    # plugins.isolation: host delivers next_call as an opaque placeholder; raising
    # makes Hermes's chain skip the middleware (fail-open), returning would
    # short-circuit every tool call (and tools/registry.py rejects None anyway).
    with pytest.raises(RuntimeError, match="cannot chain downstream"):
        middleware.on_tool_execution(
            tool_name="web_extract", args={"urls": ["https://x.test"]},
            next_call="not-a-callable",
        )


def test_no_wall_vocabulary_in_the_fixed_texts():
    for text in (middleware.TRY_BYPARR, middleware.UNREACHABLE, middleware.OPEN_FAILED):
        assert not any(word in text.lower() for word in FORBIDDEN)


def test_wake_is_cached(monkeypatch):
    calls = []

    def fake_wake(base, cache):
        calls.append(base)
        return True

    monkeypatch.setattr(wake, "ensure_ws", fake_wake)
    for _ in range(3):
        run("mcp__byparr__browser_snapshot", {}, CLEAN)

    assert len(calls) == 3  # the middleware asks every call; wake.py itself caches
