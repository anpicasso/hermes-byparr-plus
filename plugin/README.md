# hermes-byparr-plus (plugin)

A Hermes plugin that bridges [ByparrPlus](https://github.com/anpicasso/ByparrPlus) — Byparr with a Playwright-WebSocket stealth browser — into the agent without ever showing solver vocabulary to the model.

This folder is the installable plugin. The repository root's [README](../README.md) carries the full account of what the stack does and how to stand the server up.

**No tool description, error, or rewritten result ever contains the words *captcha*, *cloudflare*, *challenge*, *solver*, *bypass*, or *blocked*.** The model only ever sees "the page could not be opened; continue with `byparr_exec`". The neutral wording is deliberate: model providers are uneven about that vocabulary, and the plugin's contract with the model stays technical.

## What it does

One `tool_execution` middleware, two neutral modes, both fail-open:

| Tool | Mode | What happens |
| --- | --- | --- |
| `web_extract` | neutral fallback | A walled result is retried through the solver's `POST /load` and returned as clean text. A failed retry becomes a neutral error pointing at `byparr_exec` — the wall never reaches the model. |
| `browser_exec` | neutral pointer | A walled result is replaced with a neutral error that names the target URL (read out of the executed code) and `byparr_exec`. The interaction is never replayed in another browser. |

Plus the browser tool itself:

**`byparr_exec`** — model-written Python run as the body of an async function against the stealth Firefox over the solver's WebSocket, with `browser/context/page` (raw playwright objects) and helpers (`goto`, `click`, `fill`, `press`, `snapshot`, `evaluate`, `screenshot`, `cookies`, `tabs`, `new_tab`, `wait_for`) pre-imported. The connection is opened lazily (the first call wakes the browser via `GET /ws_endpoint`) and reused; calls are serialized; a timeout cancels the run; a reconnect is announced in the output because a fresh browser has none of the earlier session's state. Complex tasks use the raw playwright API directly — the helpers are ergonomics, not a boundary.

## Requirements

- A ByparrPlus server with the Playwright WebSocket mode enabled and a deterministic endpoint:
  `BROWSER_WS_HOST=127.0.0.1` `BROWSER_WS_PORT=9223` (default path is `byparr`, so the URL is `ws://127.0.0.1:9223/byparr`).
  Loopback only: the WebSocket endpoint is unauthenticated by design.
- **The server must carry the invisible-playwright null fix** (upstream [PR #667](https://github.com/oss-invisible/playwright/pull/667), issue #666): without it, stock Node clients die on `newPage` with `Cannot find object to "__adopt__"`. Server-side fix; the plugin needs nothing special.
- The plugin env needs `playwright==1.61.0` (declared in the manifest) — the pairing invisible-playwright documents.

## Install

```bash
hermes plugins install anpicasso/hermes-byparr-plus/plugin
```

## Settings

| Key | Default | Meaning |
| --- | --- | --- |
| `solver_url` | `http://127.0.0.1:8191` | ByparrPlus base URL (`BYPARR_PLUS_URL` wins) |
| `auto_fallback` | `true` | web_extract neutral fallback |
| `nudge_on_walls` | `true` | browser_exec neutral pointer |
| `max_result_chars` | `20000` | How much of a result is scanned |

## Under `plugins.isolation: host`

Hermes skips plugin CLI commands in that mode (none remain here) and delivers the
middleware's `next_call` uncallable; the middleware raises instead of returning,
so Hermes's chain skips it and the tool runs — nothing short-circuits.

## Note on the Microsoft MCP route

The plugin previously installed the official `@playwright/mcp` under the name `byparr` as an opt-in alternative surface. It was removed: `byparr_exec` covers the same ground with the server's own client pairing (no second dependency chain to maintain), and the MCP brought a second version-pairing risk (npm alpha `playwright-core`) for no capability we use. The code lives in git history if the refs-based snapshot layer is ever wanted back.

## Credits

- Shape after the official [camofox](https://github.com/NousResearch/hermes-official-plugins) plugin, Nous Research (MIT).
- Middleware pattern derived from [byparr-tools](https://github.com/apoapostolov/hermes-agent-awesome-plugins) by Apostol Apostolov (MIT).

MIT — see [LICENSE](../LICENSE).
