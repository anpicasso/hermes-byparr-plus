"""Portable settings for byparr-plus.

No machine-specific default lives here beyond the standard local server port;
every deployment overrides it through the plugin's Settings page or the
BYPARR_PLUS_URL variable.
"""
from __future__ import annotations

import os
from typing import Any, Dict

DEFAULTS: Dict[str, Any] = {
    "server_url": "http://127.0.0.1:8191",
    "proxy": "",
    "auto_fallback": True,
    "nudge_on_errors": True,
    "max_result_chars": 20000,
    "max_pages_per_session": 5,
}


class Settings:
    """Snapshot of plugin settings with defaults, read once in register()."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx

    def get(self, key: str) -> Any:
        default = DEFAULTS.get(key, "")
        value = default
        if self._ctx is not None and hasattr(self._ctx, "get_config"):
            try:
                value = self._ctx.get_config(key, default)
            except Exception:  # noqa: BLE001 - a broken ctx must not break a tool
                value = default
        if key == "server_url":
            env = os.environ.get("BYPARR_PLUS_URL")
            if env:
                return env.rstrip("/")
        if value is None:
            return default
        return value

    def server_url(self) -> str:
        return str(self.get("server_url")).rstrip("/")

    def proxy(self) -> str:
        """Default context proxy, empty for direct egress. BYPARR_PROXY_URL overrides."""
        value = str(self.get("proxy") or "").strip()
        env = os.environ.get("BYPARR_PROXY_URL")
        if env is not None:
            value = env.strip()
        return value.rstrip("/")

    def bool_key(self, key: str) -> bool:
        value = self.get(key)
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)

    def int_key(self, key: str) -> int:
        try:
            return max(0, int(self.get(key)))
        except (TypeError, ValueError):
            return int(DEFAULTS.get(key, 0))
