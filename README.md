# hermes-byparr-plus

A Hermes plugin that gives the agent a **fingerprint-spoofed stealth Firefox** for pages that block normal automation — Cloudflare-style browser challenges, 403 walls, interstitials — while keeping that vocabulary out of the model's context.

## What this actually is (the honest version)

Three layers, built in the open:

1. **[invisible-playwright](https://github.com/oss-invisible/playwright)** — a fork of Playwright with a patched Firefox whose fingerprint resists automated-browser detection (the "spoofing"). It also ships a WebSocket server mode (`launch_server`) so the browser can be driven remotely.
2. **[Byparr](https://github.com/ThePhaseless/Byparr)** — an HTTP service around that browser, FlareSolverr-compatible: you give it a URL, it opens the page in the stealth browser, waits out / interacts with the browser-level challenge, and returns the content. It handles the *passive* class of Cloudflare checks (the ones a real browser passes by existing) and can extract Turnstile widget tokens server-side. It does **not** solve image captchas or reCAPTCHA — those stay human work.
3. **ByparrPlus (this fork, [anpicasso/ByparrPlus](https://github.com/anpicasso/ByparrPlus))** — our fork adding: document-status semantics, form POSTs through the solver session, one-shot `wait_for`/`evaluate` hooks on `/v1`, telemetry off, and the WebSocket control mode the plugin drives. It is proposed upstream as [PR #469](https://github.com/ThePhaseless/Byparr/pull/469) — if it merges, the plugin points at upstream Byparr; until then, this repo's build is the source.

The **plugin** (in [`plugin/`](plugin/)) is the Hermes integration: it retries `web_extract` through the solver when a page is walled, redirects the agent's interactive browser work to `byparr_exec` when the standard browser can't open a page, and never shows the model words like *captcha*, *cloudflare*, *solver* or *bypass* — model providers are uneven about that vocabulary, and the plugin's job is to work without tripping anyone's filters. The neutrally-worded surface is deliberate engineering, not concealment: this README is the honest account.

## Installing the server (ByparrPlus) while the upstream PR is open

### Docker (recommended)

```bash
git clone https://github.com/anpicasso/ByparrPlus
cd ByparrPlus
docker build -t byparrplus .
```

Run it with the WebSocket mode on and a deterministic endpoint (that is what the plugin expects):

```yaml
services:
  byparr:
    image: byparrplus
    ports:
      - "127.0.0.1:8191:8191"
    environment:
      BROWSER_WS_HOST: 127.0.0.1
      BROWSER_WS_PORT: "9223"        # BROWSER_WS_PATH defaults to `byparr`
    shm_size: "1gb"
    tmpfs:
      - /tmp:exec,mode=1777,size=1G
```

Never mount anything over `/cache` (it holds the baked-in browser). Once upstream merges #469 (or you prefer to track it), point the build at `ThePhaseless/Byparr` instead — the plugin contract is the same.

### Host (no Docker)

Byparr runs fine outside a container too — it is a Python app:

```bash
git clone https://github.com/anpicasso/ByparrPlus
cd ByparrPlus
uv sync
BROWSER_WS_HOST=127.0.0.1 BROWSER_WS_PORT=9223 uv run main.py
```

Same env vars, same endpoints. The browser needs Firefox system libs (the Docker image bakes them in; on a host install them once).

### The stock-node-client fix

Until [oss-invisible/playwright#667](https://github.com/oss-invisible/playwright/pull/667) ships in a release, the WebSocket server sends a `null` channel field that breaks stock Node clients (Microsoft's `@playwright/mcp`, anything node). Python clients (what this plugin uses) are unaffected. Our deployment patches `invisible_playwright/_juggler/remote.py` in the server's venv; a clean Docker build from our fork bakes the same one-file patch. After #667 merges upstream this paragraph disappears.

## Installing the plugin

```bash
hermes plugins install anpicasso/hermes-byparr-plus/plugin
```

(the `plugin` subdirectory is what Hermes expects — the repo root carries this honest README). See [`plugin/README.md`](plugin/README.md) for the plugin's own documentation: settings, how the middleware behaves, and the `byparr_exec` contract.

## Status

- Upstream Byparr PR: [#469](https://github.com/ThePhaseless/Byparr/pull/469) — open
- invisible-playwright null fix: [#667](https://github.com/oss-invisible/playwright/pull/667) — open, plugin unaffected either way (Python client)
- The fork tracks upstream: when #469's fate is decided, this README's build section updates to match.

MIT — see [LICENSE](LICENSE). Credits: shaped after the official Hermes [camofox](https://github.com/NousResearch/hermes-official-plugins) plugin (Nous Research, MIT); middleware pattern from [byparr-tools](https://github.com/apoapostolov/hermes-agent-awesome-plugins) by Apostol Apostolov (MIT).
