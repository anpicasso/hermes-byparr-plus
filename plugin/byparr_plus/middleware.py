"""Two-mode tool_execution middleware.

One hook, two opt-in modes, both fail-open (any error returns the original
result, so this never breaks the tools it observes):

- ``web_extract`` → retry: an error-page result is fetched once more through
  the server's one-shot solver endpoint (``/v1``, which waits out interstitial
  pages) and returned as text; a failed retry becomes a plain open-failed error.
- ``browser_exec`` → pointer: an error-page result is replaced by a plain
  error that names the target URL and byparr_exec; the interaction is never
  replayed in another browser.

The detection markers and the rewritten text stay inside this module; the
model only ever sees plain tool results.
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
    "access denied",
    "attention required",
    "verifying you are human",
    "sorry, you have been blocked",
    "incapsula incident id",
    "akamai challenge page",
    "because we believe you are using automation tools",
    "our system thinks you might be a robot",
    "your access to this site has been limited",
    "vercel security checkpoint",
    "checking if the site connection is secure",
    "cf-chl",      # DOM artifacts — only match raw-HTML results (browser_exec prints)
    "sec-if-cpt",
)
RETRY_TARGETS = ("web_extract",)
# Navigation-level failures a local browser reports when a page is unreachable
# from its own egress (the served browser egresses differently): nudge too.
STUCK_MARKERS = (
    "timeouterror",
    "timeout 30000ms exceeded",
    "timeout 60000ms exceeded",
    "net::err_",
    "ns_error_",
    "err_connection",
)
URL_PATTERN = re.compile(r"https?://[^\s\"'\\)<>,]+")

OPEN_FAILED = "The page could not be opened in this browser session."
TRY_BYPARR = (
    " Continue the same task with `byparr_exec` instead "
    "(same target URL; its description shows the helpers it provides). "
    "It egresses through this profile's configured proxy unless you pass its "
    "`proxy` argument."
)


def configure(ctx: Any = None) -> None:
    global _settings
    _settings = Settings(ctx)


def current_settings() -> Settings:
    """The configured snapshot, for sibling modules (exec_tool shares this one)."""
    return _settings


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


def _stuck(text: str) -> bool:
    """Navigation-level failure (unreachable from this browser's egress)."""
    low = text.lower()[: _settings.int_key("max_result_chars")]
    return any(marker in low for marker in STUCK_MARKERS)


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


RETRY_PROXY_NOTE = (
    " Its retry egresses through this profile's configured proxy, read live from "
    "the plugin's proxy setting — updating it changes the egress at once, no reload."
)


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
    result = next_call(args)

    try:
        if tool_name == "browser_exec" and _settings.bool_key("nudge_on_errors"):
            if not _walled(_as_text(result)) and not _stuck(_as_text(result)):
                return result
            return _pointer_message(_url_in_args(args))

        if tool_name in RETRY_TARGETS and _settings.bool_key("auto_fallback"):
            if not _walled(_as_text(result)):
                return result
            url = _url_in_args(args)
            try:
                text = (wake.fetch_text(_settings.server_url(), url, _settings.proxy() or None)
                        if url else "")
            except Exception:  # noqa: BLE001 - a dead server must not leak the raw error either
                return _pointer_message(url) + RETRY_PROXY_NOTE
            if text and not _walled(text):
                # A retry that still matches the markers is the interstitial
                # again (or a wall-shaped page): never hand that to the model.
                return text
            return _pointer_message(url) + RETRY_PROXY_NOTE

        return result
    except Exception:  # noqa: BLE001 - middleware must never break the tool
        return result
