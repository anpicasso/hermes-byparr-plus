"""Hermes entry point: browser execution and HTTP fallback middleware."""


def register(ctx):
    from .byparr_plus import exec_tool, middleware
    from .byparr_plus.vault import ByparrPages

    pages = ByparrPages(ctx.redact_text)
    if ctx.register_browser_page_backend(pages) is None:
        raise RuntimeError("Hermes refused the Vault backend; use a reviewed bundled build or switch to main")
    ctx.on_unload(pages.shutdown)
    ctx.register_hook("on_session_end", pages.close)

    middleware.configure(ctx)
    settings = middleware.current_settings()

    def byparr_exec(args, task_id=None, session_id=None, conversation_id=None):
        if not isinstance(args, dict) or args.keys() - {"code", "timeout_s"} or pages.owns(task_id):
            return pages.handle(args, task_id=task_id)
        return exec_tool.byparr_exec(ctx, settings, args, task_id=task_id, session_id=session_id,
                                     conversation_id=conversation_id)

    ctx.register_middleware("tool_execution", middleware.on_tool_execution)
    tool = ctx.register_tool(
        name="byparr_exec",
        # Disabling code_execution must also remove this Python entry point.
        toolset="code_execution",
        schema={
            "description": (
                "For login, start with vault_action=goto and the site's exact HTTPS URL, NOT code. "
                "Verify the origin, use browser_vault list then fill, never pass secrets here. "
                "Continue on that same tab with vault_action=click (text: exact button/link name), "
                "snapshot, status, same-origin goto or close. If redirect_origin appears, verify it independently. "
                "Only for expected SSO redirects, use vault_action=follow with url set to that exact HTTPS origin. "
                "Recheck the page before filling. Close before switching browsers. "
                "Use either vault_action or code, never both. For ordinary browsing only, provide code instead: "
                "Python run as an async function by Hermes execute_code on the configured "
                "backend, with its approvals and no nested Hermes tools. Control the "
                "ByparrPlus browser via Playwright: browser, context, page and asyncio. "
                "Awaitable helpers: goto(url), back(), click(selector), fill(selector, text), "
                "press(key), snapshot(), evaluate(js), screenshot(path?) (plain PNG/JPEG "
                "filename only; returns a backend path), cookies(), tabs(), new_tab(url), "
                "wait_for(selector='', state_name=''). print() gives output; return a "
                "JSON value for result. Example: await goto('https://example.com'); "
                "print(await snapshot()). Stay in this browser for the task: cookies and "
                "tabs persist while the session kernel and connection survive."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "vault_action": {"type": "string", "enum": ["goto", "follow", "click", "status", "snapshot", "close"]},
                    "url": {"type": "string", "description": "HTTPS URL for goto; exact landing origin without path for follow."},
                    "text": {"type": "string", "maxLength": 128, "description": "Required only for vault_action=click."},
                    "code": {"type": "string"},
                    "timeout_s": {"type": "number", "maximum": 1800,
                                  "description": "Positive seconds, default 180. Hermes's deadline also applies."},
                },
                "additionalProperties": False,
            },
        },
        handler=byparr_exec,
    )
    if tool is None:
        raise RuntimeError("Hermes refused byparr_exec")
