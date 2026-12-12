# hermes-byparr-plus (plugin)

A Hermes plugin that adds `byparr_exec` — model-written Python with full Playwright access through a ByparrPlus instance's WebSocket endpoint — plus a `tool_execution` middleware that keeps `web_extract` and `browser_exec` useful when a site answers them with error pages instead of content.

This folder is the installable plugin, and the documentation below covers everything needed to use and configure it.

## What it does

One `tool_execution` middleware, two modes, both fail-open (an error inside the middleware never breaks the tool it observes):

| Tool | Mode | What happens |
| --- | --- | --- |
| `web_extract` | retry | When the default fetch returns an error page (HTTP 403 and similar), the URL is fetched once more through the server's one-shot solver endpoint (`POST /v1`, which waits out interstitial pages) and the page text is returned. If that also fails, the tool error is replaced with a plain "the page could not be opened" note pointing at `byparr_exec`. |
| `browser_exec` | pointer | When the local browser returns an error of the same kind, the error is replaced with a plain note that names the target URL (read out of the executed code) and `byparr_exec`. The interaction is not replayed elsewhere — the agent decides. |

And the browsing tool itself:

**`byparr_exec`** — model-written Python run as the body of an async function against the browser session of your ByparrPlus instance, over Playwright's WebSocket protocol, with `browser/context/page` (raw Playwright objects) and helpers (`goto`, `click`, `fill`, `press`, `snapshot`, `evaluate`, `screenshot`, `cookies`, `tabs`, `new_tab`, `wait_for`) pre-imported. **Each agent session gets its own browsing context** — own cookies and tabs, keyed on Hermes's `session_id`, so concurrent agents never share or grab each other's page (one lock per session; different sessions run in parallel). The connection opens lazily (the first call wakes the browser via `GET /ws_endpoint`) and is reused across the session's calls; a timeout cancels that call; a reconnect is announced in the output because a fresh context has none of the earlier state. The context is released when the agent's conversation ends (`on_session_end`). Complex tasks use the raw Playwright API directly — the helpers are ergonomics, not a boundary.

## Requirements

- A ByparrPlus server (anpicasso/ByparrPlus on GitHub carries deployment instructions) with the WebSocket mode enabled:
  `BROWSER_WS_HOST=127.0.0.1` `BROWSER_WS_PORT=9223` (default path is `byparr`, so the URL is `ws://127.0.0.1:9223/byparr`).
  Loopback only: the WebSocket endpoint is unauthenticated by design and grants full browser control.
- The plugin pins `playwright==1.61.0` (declared in the manifest) to match the server's bundled Playwright version.

## Install

```bash
hermes plugins install anpicasso/hermes-byparr-plus/plugin
```

## Settings

| Key | Default | Meaning |
| --- | --- | --- |
| `server_url` | `http://127.0.0.1:8191` | ByparrPlus base URL (`BYPARR_PLUS_URL` wins) |
| `auto_fallback` | `true` | web_extract retry |
| `nudge_on_errors` | `true` | browser_exec pointer |
| `max_result_chars` | `20000` | How much of a result is scanned |
| `max_pages_per_session` | `5` | Pages a `byparr_exec` session keeps open. Reaching the cap closes the oldest pages (never the active one) on the next `new_tab`, with a note in the output saying so; pages keep their state for the whole task, so unbounded accumulation is what can exhaust the browser container's memory. Raise it for tab-heavy tasks. |

## Under `plugins.isolation: host`

Hermes skips plugin CLI commands in that mode (none remain here) and delivers the
middleware's `next_call` uncallable; the middleware raises instead of returning,
so Hermes's chain skips it and the tool runs — nothing short-circuits.

## Note on the Microsoft MCP route

The plugin previously installed the official `@playwright/mcp` under the name `byparr` as an opt-in alternative surface. It was removed: `byparr_exec` covers the same ground with the server's own client pairing (no second dependency chain to maintain), and the MCP brought a second version-pairing risk (npm alpha `playwright-core`) for no capability we use. The code lives in git history if the refs-based snapshot layer is ever wanted back.

## Credits

- Shape after the official [camofox](https://github.com/NousResearch/hermes-official-plugins) plugin, Nous Research (MIT).
- Middleware pattern derived from [byparr-tools](https://github.com/apoapostolov/hermes-agent-awesome-plugins) by Apostol Apostolov (MIT).

MIT — see [LICENSE](LICENSE).
