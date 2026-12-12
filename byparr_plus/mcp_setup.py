"""`hermes byparr-plus setup|status` — install the byparr browser MCP.

`setup` writes a small npm project under ~/.byparr-plus/mcp that pins
@playwright/mcp to a version whose bundled Playwright speaks the 1.61 juggler
protocol of invisible-playwright (npm's override forces playwright==1.61.0,
matching the solver's own pin), writes the MCP config pointing at the solver's
fixed WebSocket endpoint, runs `npm install`, and registers the server with
`hermes mcp add byparr`. `status` reports each of those steps without changing
anything.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

MCP_NAME = "byparr"
MCP_VERSION = "0.0.76"          # last @playwright/mcp line pinned to a playwright 1.61 wire
PLAYWRIGHT_PIN = "1.61.0"       # matches invisible-playwright 0.63.1's bundled engine
DEFAULT_WS_URL = "ws://127.0.0.1:9223/byparr"
DEFAULT_SOLVER_URL = "http://127.0.0.1:8191"

PACKAGE_JSON = {
    "name": "byparr-plus-mcp",
    "private": True,
    "dependencies": {"@playwright/mcp": MCP_VERSION},
    "overrides": {"playwright": PLAYWRIGHT_PIN},
}


def data_dir() -> Path:
    return Path(os.environ.get("BYPARR_PLUS_DATA_DIR", str(Path.home() / ".byparr-plus"))) / "mcp"


def ws_url() -> str:
    return os.environ.get("BYPARR_WS_URL", DEFAULT_WS_URL)


def solver_url() -> str:
    return os.environ.get("BYPARR_PLUS_URL", DEFAULT_SOLVER_URL).rstrip("/")


def _run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, **kwargs)  # type: ignore[arg-type]


def write_project(directory: Path) -> list[str]:
    """Write package.json and config.json; return the written paths."""
    directory.mkdir(parents=True, exist_ok=True)
    package = directory / "package.json"
    package.write_text(json.dumps(PACKAGE_JSON, indent=2) + "\n")
    config = directory / "config.json"
    config.write_text(json.dumps(
        {"browser": {"browserName": "firefox", "remoteEndpoint": ws_url()}},
        indent=2,
    ) + "\n")
    return [str(package), str(config)]


def node_modules_ready(directory: Path) -> bool:
    cli = directory / "node_modules" / "@playwright" / "mcp" / "cli.js"
    return cli.is_file()


def install_deps(directory: Path) -> tuple[bool, str]:
    result = _run(["npm", "install", "--prefix", str(directory)])
    if result.returncode != 0:
        return False, (result.stderr or result.stdout).strip()[-1500:]
    return node_modules_ready(directory), ""


def register_mcp(directory: Path) -> tuple[bool, str]:
    cli = directory / "node_modules" / "@playwright" / "mcp" / "cli.js"
    config = directory / "config.json"
    result = _run([
        "hermes", "mcp", "add", MCP_NAME, "--",
        "node", str(cli), "--config", str(config),
    ])
    if result.returncode != 0:
        return False, (result.stderr or result.stdout).strip()[-1500:]
    return True, result.stdout.strip()[-500:]


def mcp_registered() -> bool:
    result = _run(["hermes", "mcp", "list"])
    if result.returncode != 0:
        return False
    return any(line.split()[0:1] == [MCP_NAME] for line in result.stdout.splitlines())


def solver_health() -> tuple[bool, str]:
    try:
        import urllib.request
        with urllib.request.urlopen(solver_url() + "/health", timeout=10) as resp:
            return resp.status == 200, ""
    except OSError as exc:
        return False, str(exc)


def cmd_setup(args: object) -> int:
    directory = data_dir()
    written = write_project(directory)
    print(f"Wrote {' and '.join(written)}")
    print(f"WebSocket endpoint: {ws_url()}")

    ok, detail = install_deps(directory)
    if not ok:
        print("npm install failed:" + (f"\n{detail}" if detail else ""), file=sys.stderr)
        return 1
    print("Installed @playwright/mcp with playwright pinned to " + PLAYWRIGHT_PIN)

    ok, detail = register_mcp(directory)
    if not ok:
        print("hermes mcp add failed:" + (f"\n{detail}" if detail else ""), file=sys.stderr)
        print("Run it manually, then `/reload mcp`.", file=sys.stderr)
        return 1
    print(detail)
    print("Done. Restart the browser server with the WebSocket mode enabled "
          "(BROWSER_WS_HOST=127.0.0.1) and run `/reload mcp` in Hermes.")
    return 0


def cmd_status(args: object) -> int:
    directory = data_dir()
    rows = [
        ("config", "written" if (directory / "config.json").is_file() else "missing"),
        ("node_modules", "ready" if node_modules_ready(directory) else "missing"),
        ("mcp registered", "yes" if mcp_registered() else "no"),
    ]
    ok, detail = solver_health()
    rows.append(("solver /health", "ok" if ok else f"unreachable ({detail})"))
    for name, state in rows:
        print(f"{name:16s} {state}")
    if not ok:
        print("Start the solver with the WebSocket mode on: "
              "BROWSER_WS_HOST=127.0.0.1 BROWSER_WS_PORT=9223", file=sys.stderr)
        return 1
    return 0


def register_cli(parser: object) -> None:
    """Wire up `hermes byparr-plus setup|status` (called by register())."""
    subs = parser.add_subparsers(dest="byparr_plus_command", required=False)  # type: ignore[attr-defined]
    subs.add_parser("setup", help="Write the MCP project, npm install, and register the byparr MCP")
    subs.add_parser("status", help="Show solver, MCP project and registration state")
    parser.set_defaults(func=dispatch)  # type: ignore[attr-defined]


def dispatch(args: object) -> int:
    command = getattr(args, "byparr_plus_command", None)
    handler = cmd_status if command is None else {
        "setup": cmd_setup,
        "status": cmd_status,
    }.get(command)
    if handler is None:
        print(f"unknown subcommand: {command}", file=sys.stderr)
        return 2
    return handler(args)


if __name__ == "__main__":
    # Standalone form: `python -m byparr_plus.mcp_setup setup` (used when
    # plugins.isolation: host skips register_cli_command).
    import argparse

    _parser = argparse.ArgumentParser(
        prog="byparr-plus-mcp", description="Install the byparr browser MCP"
    )
    register_cli(_parser)
    sys.exit(dispatch(_parser.parse_args()))
