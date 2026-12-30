"""Build a visible Python cell; only Hermes's execute_code may run it."""
from __future__ import annotations

import json
from pathlib import Path
from textwrap import indent
from urllib.parse import urlsplit

from .config import DEFAULTS, Settings

_RUNTIME = Path(__file__).with_name("browser.py").read_text(encoding="utf-8")
_RESULT = "\n__byparr_result__="


def _cell(code: str, key: tuple, max_pages: int, timeout_s: float) -> str:
    # Minimize the backend environment before any submitted source; keep the code
    # near the top of the approval preview, not behind the Playwright helpers.
    return f"""def _byparr_cell():
    import os
    keep = {{"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP", "SYSTEMROOT", "WINDIR"}}
    for name in list(os.environ):
        if name.upper() not in keep:
            del os.environ[name]

    async def action(browser, context, page, goto, back, click, fill, press, snapshot,
                     evaluate, screenshot, cookies, tabs, new_tab, wait_for):
{indent(code, '        ')}
        pass

{indent(_RUNTIME, '    ')}
    result = _run(action, {key!r}, {max_pages}, {timeout_s})
    print({_RESULT!r} + json.dumps(result, ensure_ascii=False))
_byparr_cell()
"""


def _result(raw: str) -> str:
    # Keep denials, errors, redaction and any spill metadata from Hermes intact.
    reply = json.loads(raw)
    if reply.get("status") != "success" or reply.get("error"):
        return raw
    text, marker, payload = reply.get("output", "").rpartition(_RESULT)
    if not marker:
        return raw
    value, _, rest = payload.partition("\n")
    try:
        reply["result"] = json.loads(value)
    except ValueError:  # a large return value may have been clipped by execute_code
        return raw
    reply["output"] = (text + rest).rstrip("\n")
    return json.dumps(reply, ensure_ascii=False)


def byparr_exec(ctx, settings: Settings, args: dict, *, task_id=None, session_id=None,
                conversation_id=None) -> str:
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        return json.dumps({"error": "code is required"})
    timeout = args.get("timeout_s", 180)
    if type(timeout) not in (int, float) or not 0 < timeout <= 1800:
        return json.dumps({"error": "timeout_s must be positive and at most 1800 seconds"})
    owner = session_id or conversation_id or task_id
    if not owner:
        return json.dumps({"error": "byparr_exec requires a Hermes session or task"})
    url = settings.server_url()
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.query or parsed.fragment):
            raise ValueError
    except ValueError:
        return json.dumps({"error": "Use an HTTP(S) server_url without credentials, query or fragment"})
    cap = settings.int_key("max_pages_per_session") or DEFAULTS["max_pages_per_session"]
    proxy = str(args.get("proxy") or "").strip() or settings.proxy()
    try:
        parsed = urlsplit(proxy)
        if proxy and (parsed.scheme not in ("http", "https", "socks5") or not parsed.hostname
                      or parsed.username is not None or parsed.query or parsed.fragment):
            raise ValueError
    except ValueError:
        return json.dumps({"error": "proxy must be an http(s) or socks5 URL without credentials, query or fragment"})
    # Explicit [] grants no nested RPC tools. Never fall back to running code here.
    raw = ctx.dispatch_tool(
        "execute_code", {"code": _cell(code, (owner, url, proxy), cap, timeout)},
        task_id=task_id or owner, session_id=session_id, conversation_id=conversation_id, enabled_tools=[],
    )
    return _result(raw)
