"""Hermes entry point: browser execution and HTTP fallback middleware."""


def register(ctx):
    from .byparr_plus import exec_tool, middleware

    middleware.configure(ctx)
    settings = middleware.current_settings()

    def byparr_exec(args, task_id=None, session_id=None, conversation_id=None):
        return exec_tool.byparr_exec(ctx, settings, args, task_id=task_id, session_id=session_id,
                                     conversation_id=conversation_id)

    ctx.register_middleware("tool_execution", middleware.on_tool_execution)
    ctx.register_tool(
        name="byparr_exec",
        # Disabling code_execution must also remove this Python entry point.
        toolset="code_execution",
        schema={
            "description": (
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
                    "code": {"type": "string"},
                    "timeout_s": {"type": "number", "maximum": 1800,
                                  "description": "Positive seconds, default 180. Hermes's deadline also applies."},
                },
                "required": ["code"],
            },
        },
        handler=byparr_exec,
    )
