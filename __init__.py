"""Hermes plugin entry point for byparr-plus.

Registers one tool_execution middleware with three neutral modes and the
`hermes byparr-plus setup|status` CLI. It exposes no tools of its own: the
browser tools come from the `byparr` MCP that `setup` installs.
"""


def register(ctx):
    from .byparr_plus import middleware, mcp_setup

    middleware.configure(ctx)
    ctx.register_middleware("tool_execution", middleware.on_tool_execution)
    ctx.register_cli_command(
        "byparr-plus",
        help="Stealth browser bridge: install the byparr browser MCP and check the solver",
        setup_fn=mcp_setup.register_cli,
        handler_fn=mcp_setup.dispatch,
        description="Manage the byparr browser MCP and check the Byparr solver state",
    )
