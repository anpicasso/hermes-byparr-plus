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

    def fake_fetch_text(base, url):
        calls.append((base, url))
        return "Clean article text"

    monkeypatch.setattr(wake, "fetch_text", fake_fetch_text)
    out = run("web_extract", {"urls": [URL]}, WALLED)

    assert out == "Clean article text"
    assert calls == [(SOLVER, URL)]


def test_web_extract_failed_retry_becomes_a_neutral_error(monkeypatch):
    monkeypatch.setattr(wake, "fetch_text", lambda base, url: "")
    out = run("web_extract", {"url": URL}, WALLED)

    assert OPEN_FAILED_MARKER in out
    assert URL in out
    assert not any(word in out.lower() for word in FORBIDDEN)


def test_web_extract_retry_that_still_matches_markers_never_reaches_the_model(monkeypatch):
    """A 'successful' retry whose text is still a wall goes neutral, not raw."""
    monkeypatch.setattr(
        wake, "fetch_text", lambda base, url: "Verifying you are human... please wait"
    )
    out = run("web_extract", {"url": URL}, WALLED)

    assert OPEN_FAILED_MARKER in out
    assert "verifying" not in out.lower()
    assert not any(word in out.lower() for word in FORBIDDEN)


def test_new_wall_markers_from_the_vendor_survey_match(monkeypatch):
    """Every surveyed vendor interstitial fires the retry (fetch_text gets called)."""
    retried: list[str] = []

    def fake_fetch_text(base, url):
        retried.append(url)
        return ""

    monkeypatch.setattr(wake, "fetch_text", fake_fetch_text)
    for walled in (
        "Verifying you are human. This may take a few seconds.",
        "Sorry, you have been blocked. You are unable to access this site.",
        "Request unsuccessful. Incapsula incident id: 42.",
        "Akamai Challenge Page. Please verify.",
        "Access denied because we believe you are using automation tools.",
        "Our system thinks you might be a robot.",
        "Your access to this site has been limited by the administrator.",
        "Vercel Security Checkpoint: verifying your browser.",
        "Checking if the site connection is secure.",
    ):
        out = run("web_extract", {"urls": [URL]}, walled)
        assert OPEN_FAILED_MARKER in out, walled  # detected → retried → neutral

    assert len(retried) == 9


def test_web_extract_clean_result_is_untouched(monkeypatch):
    def fail(base, url):
        pytest.fail("must not retry a clean result")

    monkeypatch.setattr(wake, "fetch_text", fail)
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


def test_unknown_tool_passes_through():
    assert run("terminal", {"command": "ls"}, "out") == "out"


def test_a_solver_failure_neutralizes_instead_of_leaking_the_wall(monkeypatch):
    def boom(base, url):
        raise RuntimeError("solver down")

    monkeypatch.setattr(wake, "fetch_text", boom)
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
    for text in (middleware.TRY_BYPARR, middleware.OPEN_FAILED):
        assert not any(word in text.lower() for word in FORBIDDEN)




def test_browser_exec_stuck_navigation_also_nudges(monkeypatch):
    """A page unreachable from the local egress (timeout) points at byparr_exec."""
    stuck = "playwright._impl._errors.TimeoutError: Page.goto: Timeout 30000ms exceeded"
    out = run("browser_exec", {"code": "new_tab(" + repr(URL) + ")"}, stuck)
    assert OPEN_FAILED_MARKER in out
    assert URL in out


def test_browser_exec_clean_result_with_timeout_word_is_untouched():
    """A page that merely MENTIONS a timeout is not a navigation failure."""
    clean = "The page explains its request timeout policy. Done."
    assert run("browser_exec", {"code": "print(page.content())"}, clean) == clean
