# hermes-byparr-plus

A Hermes plugin that bridges [ByparrPlus](https://github.com/anpicasso/ByparrPlus) — Byparr with a Playwright-WebSocket stealth browser — into the agent without ever showing solver vocabulary to the model.

**No tool description, error, or rewritten result ever contains the words *captcha*, *cloudflare*, *challenge*, *solver*, *bypass*, or *blocked*.** The model only ever sees "the page could not be opened; continue with the `byparr` browser tools".

## What it does

One `tool_execution` middleware, three neutral modes, all fail-open:

| Tool | Mode | What happens |
| --- | --- | --- |
| `web_extract` | neutral fallback | A walled result is retried through the solver's `POST /load` and returned as clean text. A failed retry becomes a neutral error pointing at the browser tools — the wall never reaches the model. |
| `browser_exec` | neutral pointer | A walled result is replaced with a neutral error that names the target URL (read out of the executed code) and the `byparr` browser tools. The interaction is never replayed in another browser. |
| `mcp__byparr__browser_*` | wake + scrub | The solver's stealth browser is woken on demand via `GET /ws_endpoint` before the call, and a walled result is replaced with a neutral error. |

## Requirements

- A ByparrPlus server with the Playwright WebSocket mode enabled and a deterministic endpoint:
  `BROWSER_WS_HOST=127.0.0.1` `BROWSER_WS_PORT=9223` (default path is `byparr`, so the URL is `ws://127.0.0.1:9223/byparr`).
  Loopback only: the WebSocket endpoint is unauthenticated by design.
- **The server must carry the invisible-playwright null fix** (upstream [PR #667](https://github.com/oss-invisible/playwright/pull/667), issue #666): without it, stock Node clients (which is what the `byparr` MCP runs) die on `newPage` with `Cannot find object to "__adopt__"`. This is a server-side fix — one patch in the server's `invisible_playwright` package; the MCP needs nothing special.
- Node/npm for the MCP server.

## Install

```bash
hermes plugins install anpicasso/hermes-byparr-plus
```

## Set up the browser MCP (the browser tools live here)

The plugin registers the official Playwright MCP under the name **`byparr`** (tools `mcp__byparr__browser_navigate`, `browser_snapshot` with clickable refs, `browser_click`, `browser_type`, waits, tabs, downloads — Microsoft's tool layer, unmaintained by this plugin). `setup` pins `@playwright/mcp` 0.0.76 with `playwright==1.61.0` (a stock, non-alpha client verified against the fixed server) and points it at the solver's fixed WebSocket endpoint:

```bash
hermes byparr-plus setup      # writes ~/.byparr-plus/mcp, npm install, hermes mcp add byparr
hermes byparr-plus status     # solver health, MCP project and registration state
```

Then `/reload mcp` in Hermes. The stealth Firefox launches on demand (the plugin's wake mode pings `GET /ws_endpoint` before the first MCP browser call of a burst) and idle-closes after 30 minutes without clients (both handled by ByparrPlus).

Under `plugins.isolation: host` Hermes skips plugin CLI commands; use the standalone form then: `python -m byparr_plus.mcp_setup setup` (from the plugin directory).

The MCP endpoint is configurable with `BYPARR_WS_URL` (default `ws://127.0.0.1:9223/byparr`) and the solver with `BYPARR_PLUS_URL` or the `solver_url` setting.

## Settings

| Key | Default | Meaning |
| --- | --- | --- |
| `solver_url` | `http://127.0.0.1:8191` | ByparrPlus base URL (`BYPARR_PLUS_URL` wins) |
| `auto_fallback` | `true` | web_extract neutral fallback |
| `nudge_on_walls` | `true` | browser_exec neutral pointer |
| `wake_before_mcp` | `true` | Wake the browser before MCP browser calls |
| `wake_cache_seconds` | `30` | How long a wake check is remembered |
| `max_result_chars` | `20000` | How much of a result is scanned |

## Credits

- Shape after the official [camofox](https://github.com/NousResearch/hermes-official-plugins) plugin, Nous Research (MIT).
- Middleware pattern derived from [byparr-tools](https://github.com/apoapostolov/hermes-agent-awesome-plugins) by Apostol Apostolov (MIT).

MIT — see [LICENSE](LICENSE).
