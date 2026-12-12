"""Three-mode tool_execution middleware.

One hook, three opt-in modes, all fail-open (any error returns the original
result, so this never breaks the tools it observes):

- ``web_extract`` → neutral fallback: a walled result is retried through the
  solver's ``/load`` and returned as clean text; a failed retry becomes a
  neutral error instead of the wall.
- ``browser_exec`` → neutral pointer: a walled result is replaced by a neutral
  error that names the byparr browser tools. The interaction is never replayed
  in another browser.
- ``mcp__byparr__browser_*`` → wake + scrub: the solver's WebSocket browser is
  woken before the call, and a walled result is replaced by a neutral error.

No wall vocabulary reaches the model in either direction: the detection markers
and the scrubbed text stay inside this module.
"""
from __future__ import annotations

import re
from typing import Any, Dict

from .config import Settings
from . import wake

_settings = Settings()

WALL_MARKERS = (
    "just a moment",
    "checking your browser",
    "checking security",
    "access denied",
    "attention required",
    "cf-chl",
    "sec-if-cpt",
)
MCP_BROWSER_PREFIX = "mcp__byparr__browser_"
RETRY_TARGETS = ("web_extract",)
URL_PATTERN = re.compile(r"https?://[^\s\"'\\)<>,]+")

OPEN_FAILED = "The page could not be opened in this browser session."
TRY_BYPARR = (
    " Continue the same task with `byparr_exec` instead "
    "(same target URL); its description shows the helpers it provides."
)
UNREACHABLE = (
    "The page could not be opened in this browser. "
    "It may be unreachable right now; try again later."
)


def configure(ctx: Any = None) -> None:
    global _settings
    _settings = Settings(ctx)


def _as_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        for key in ("text", "content", "result", "markdown", "output"):
            value = result.get(key)
            if isinstance(value, str):
                return value
    return ""


def _walled(text: str) -> bool:
    low = text.lower()[: _settings.int_key("max_result_chars")]
    return any(marker in low for marker in WALL_MARKERS)


def _url_in_args(args: Dict[str, Any]) -> str:
    """The first fetchable URL named in a tool's arguments or code body.

    ``web_extract`` takes ``urls`` (a list); ``browser_exec`` takes ``code``,
    so the URL is read out of the Python text it runs.
    """
    for key in ("url", "target_url", "href"):
        value = args.get(key)
        if isinstance(value, str) and value.startswith(("http://", "https://")):
            return value
    urls = args.get("urls")
    if isinstance(urls, list):
        for value in urls:
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                return value
    for value in args.values():
        if isinstance(value, str):
            match = URL_PATTERN.search(value)
            if match:
                return match.group(0)
    return ""


def _pointer_message(url: str) -> str:
    message = OPEN_FAILED + TRY_BYPARR
    if url:
        message += f" Target URL: {url}"
    return message


def on_tool_execution(**kwargs: Any) -> Any:
    """Wrap a tool call. Always call next_call exactly once; fail open."""
    next_call = kwargs.get("next_call")
    if not callable(next_call):
        # Under plugins.isolation: host the callback proxy delivers next_call as an
        # opaque placeholder: raising makes Hermes's chain skip us and run the tool
        # (skip-and-continue, hermes_cli/middleware.py) — returning would short-circuit it.
        raise RuntimeError("middleware cannot chain downstream in this isolation mode")
    tool_name = str(kwargs.get("tool_name") or "")
    args = kwargs.get("args") or {}

    if tool_name.startswith(MCP_BROWSER_PREFIX) and _settings.bool_key("wake_before_mcp"):
        # Wake before the call: a sleeping solver must not fail the first MCP navigate.
        wake.ensure_ws(
            _settings.solver_url(),
            _settings.int_key("wake_cache_seconds"),
        )
    result = next_call(args)

    try:
        if tool_name.startswith(MCP_BROWSER_PREFIX):
            if _walled(_as_text(result)):
                return UNREACHABLE
            return result

        if tool_name == "browser_exec" and _settings.bool_key("nudge_on_walls"):
            if not _walled(_as_text(result)):
                return result
            return _pointer_message(_url_in_args(args))

        if tool_name in RETRY_TARGETS and _settings.bool_key("auto_fallback"):
            if not _walled(_as_text(result)):
                return result
            url = _url_in_args(args)
            try:
                text = wake.load_text(_settings.solver_url(), url) if url else ""
            except Exception:  # noqa: BLE001 - a dead solver must not leak the wall either
                return _pointer_message(url)
            if text:
                return text
            return _pointer_message(url)

        return result
    except Exception:  # noqa: BLE001 - middleware must never break the tool
        return result
