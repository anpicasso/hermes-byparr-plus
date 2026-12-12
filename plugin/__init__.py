"""Hermes plugin entry point for byparr-plus.

Registers one tool_execution middleware with two neutral modes, the
`byparr_exec` tool, and the `on_session_end` hook that releases the calling
agent's browsing session. The browser surface is the `byparr_exec` tool itself;
the Microsoft MCP route lives in git history (removed — see the README for why).
"""


def register(ctx):
    from .byparr_plus import exec_tool, middleware

    middleware.configure(ctx)
    exec_tool.configure(middleware.current_settings())
    ctx.register_middleware("tool_execution", middleware.on_tool_execution)
    ctx.register_hook("on_session_end", exec_tool.release_session)
    ctx.register_tool(
        name="byparr_exec",
        toolset="byparr",
        schema={
            "description": (
                "Python run as the body of an async function against the "
                "stealth Firefox (Playwright API). Pre-imported: browser, "
                "context, page (raw playwright objects — use the full API "
                "for anything else), and await-able helpers: goto(url) -> "
                "'200 url', back(), click(sel), fill(sel, text), press(key), "
                "snapshot() -> aria tree, evaluate(js), screenshot(path?), "
                "cookies(), tabs(), new_tab(url), wait_for(selector=None, "
                "state_name=None). print() returns output; a returned value "
                "lands in the result. Example: "
                "await goto('https://example.com'); print(await snapshot()). "
                "Each agent session gets its own browsing context (own "
                "cookies and tabs), which persists across calls: once a flow "
                "starts in this browser, finish it here instead of switching "
                "to the standard browser mid-task."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "timeout_s": {"type": "number", "description": "Default 180."},
                },
                "required": ["code"],
            },
        },
        handler=exec_tool.byparr_exec,
    )
