"""Hermes plugin entry point for byparr-plus.

Registers one tool_execution middleware with three neutral modes and the
`hermes byparr-plus setup|status` CLI. It exposes no tools of its own: the
browser tools come from the `byparr` MCP that `setup` installs.
"""


def register(ctx):
    from .byparr_plus import middleware, mcp_setup, exec_tool

    middleware.configure(ctx)
    ctx.register_middleware("tool_execution", middleware.on_tool_execution)
    ctx.register_tool(
        name="byparr_exec",
        toolset="byparr",
        schema={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": (
                        "Python run as the body of an async function against the "
                        "stealth Firefox (Playwright API). Pre-imported: browser, "
                        "context, page (raw playwright objects — use the full API "
                        "for anything else), and await-able helpers: goto(url) -> "
                        "'200 url', back(), click(sel), fill(sel, text), press(key), "
                        "snapshot() -> aria tree, evaluate(js), screenshot(path?), "
                        "cookies(), tabs(), new_tab(url), wait_for(sel=None, "
                        "state=None). print() returns output. Example: "
                        "await goto('https://example.com'); print(await snapshot()). "
                        "State persists across calls here (cookies, tabs, current "
                        "page): once a flow starts in this browser, finish it here "
                        "instead of switching to the standard browser mid-task."
                    ),
                },
                "timeout_s": {"type": "number", "description": "Default 120."},
            },
            "required": ["code"],
        },
        handler=exec_tool.byparr_exec,
    )
    ctx.register_cli_command(
        "byparr-plus",
        help="Stealth browser bridge: install the byparr browser MCP and check the solver",
        setup_fn=mcp_setup.register_cli,
        handler_fn=mcp_setup.dispatch,
        description="Manage the byparr browser MCP and check the Byparr solver state",
    )
