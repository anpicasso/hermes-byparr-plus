"""Solver-side helpers for byparr-plus.

Both helpers are plain HTTP against the configured Byparr instance and both
fail loudly to the caller (the middleware is what decides to fail open):

- ``ensure_ws`` wakes the Playwright WebSocket browser on demand via
  ``GET /ws_endpoint`` and remembers the success for a short while, so a burst
  of MCP browser tool calls does not ping the server on every call.
- ``load_text`` fetches one URL through ``POST /load`` and returns its
  extracted text — the same shape ``web_extract`` produces.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

_cached_until = 0.0

WAKE_TIMEOUT_SECONDS = 180   # the first wake launches a whole browser
LOAD_TIMEOUT_SECONDS = 240   # the solver owns the browser-side budget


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


def load_text(base_url: str, url: str) -> str:
    """One URL through POST /load; its extracted text, or "" when the solver fails."""
    request = urllib.request.Request(
        base_url.rstrip("/") + "/load",
        data=json.dumps({"urls": [url]}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=LOAD_TIMEOUT_SECONDS) as resp:
        results: list[dict[str, Any]] = json.loads(resp.read().decode("utf-8"))
    if not isinstance(results, list) or not results:
        return ""
    return str(results[0].get("page_content") or "")


def reset_cache() -> None:
    """Forget a remembered wake check (tests only)."""
    global _cached_until
    _cached_until = 0.0
