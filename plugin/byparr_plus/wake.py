"""Server-side helpers for byparr-plus.

Both helpers are plain HTTP against the configured Byparr instance and both
fail loudly to the caller (the middleware is what decides to fail open):

- ``ensure_ws`` wakes the Playwright WebSocket browser on demand via
  ``GET /ws_endpoint`` and remembers the success for a short while, so a burst
  of browser tool calls does not ping the server on every call.
- ``fetch_text`` fetches one URL through ``POST /v1`` — the one-shot solver
  endpoint (it waits out interstitial pages and returns the final document) —
  and returns the page's text, the same shape ``web_extract`` produces.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from typing import Any

_cached_until = 0.0

WAKE_TIMEOUT_SECONDS = 90   # the first wake launches a whole browser
FETCH_TIMEOUT_SECONDS = 240  # the server owns the browser-side budget

_EMPTY_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})
_INVISIBLE_TAGS = frozenset({"script", "style", "noscript", "template", "head"})
_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4",
    "h5", "h6", "header", "hr", "legend", "li", "main", "nav", "ol", "p", "pre",
    "section", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
})


class _TextExtractor(HTMLParser):
    """HTML to text with stdlib only: drop invisible tags, break on blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in _INVISIBLE_TAGS:
            self._skip_depth += 1
        elif tag not in _EMPTY_TAGS and tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _INVISIBLE_TAGS and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip_depth and data.strip():
            self._parts.append(data)

    def text(self) -> str:
        lines = "".join(self._parts).splitlines()
        return "\n".join(line.strip() for line in lines if line.strip())


def html_to_text(html: str) -> str:
    """The visible text of an HTML document (no scripts/styles, block breaks)."""
    if not html or "<" not in html[:1000]:  # already plain text or a JSON/XML payload
        return html
    extractor = _TextExtractor()
    try:
        extractor.feed(html)
        extractor.close()
    except Exception:  # noqa: BLE001 - never fail the retry over formatting
        return ""
    return extractor.text()


def ensure_ws(base_url: str, cache_seconds: int = 30) -> bool:
    """Ping GET /ws_endpoint so the WebSocket browser is up; True when it is."""
    global _cached_until
    if time.monotonic() < _cached_until:
        return True
    url = base_url.rstrip("/") + "/ws_endpoint"
    try:
        with urllib.request.urlopen(url, timeout=WAKE_TIMEOUT_SECONDS) as resp:
            ok = resp.status == 200
    except (urllib.error.URLError, OSError):
        return False
    if ok:
        _cached_until = time.monotonic() + max(0, cache_seconds)
    return ok


def fetch_text(base_url: str, url: str, max_timeout_ms: int = 45_000) -> str:
    """One URL through POST /v1; its extracted text, or "" when the server fails.

    ``/v1`` is the one-shot solver endpoint: the server waits out interstitial
    pages before returning, so the text is the final document, not a challenge.
    A non-200 target status still returns the document (web_extract's callers
    judge the content); a transport or API failure returns "".
    """
    request = urllib.request.Request(
        base_url.rstrip("/") + "/v1",
        data=json.dumps({"url": url, "maxTimeout": max_timeout_ms}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as resp:
            payload: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return ""
    if payload.get("status") != "ok":
        return ""
    solution = payload.get("solution") or {}
    response = str(solution.get("response") or "")
    if not response:
        return ""
    return html_to_text(response)


def reset_cache() -> None:
    """Forget a remembered wake check (tests only)."""
    global _cached_until
    _cached_until = 0.0
