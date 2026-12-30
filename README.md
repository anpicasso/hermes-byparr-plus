# ByparrPlus for Hermes — Vault edition

**Not installable through the Hermes plugin catalog.** This is `hermes-vault-compatible`, not [the standard release](https://github.com/anpicasso/hermes-byparr-plus/tree/main). The catalog lists the standard `community` edition only. This branch will not be submitted as a community catalog installation: [Hermes requires](https://hermesagent.com/docs/developer-guide/browser-vault-plugin#browser-page-backends) a bundled page backend or a `verified`/`official` catalog installation at its reviewed pin. A Git URL, local user plugin or `--ref` cannot authorize it. Registration fails if Hermes refuses the backend.

<<<<<<< HEAD
One plugin (`byparr-plus`), one Byparr tool (`byparr_exec`). Use `vault_action` from the first navigation for login and continue on the same protected tab after `browser_vault` fills the form. Use `code` for ordinary Playwright work **outside** the protected tab. The two paths do not share tabs, cookies or storage: unrestricted Python could intercept credentials even before a fill.
=======
## Why Vault support lives on a separate branch

The catalog edition (`main`) runs `byparr_exec` through `execute_code`. It does **not** receive Vault credentials. The [hermes-vault-compatible branch](https://github.com/anpicasso/hermes-byparr-plus/tree/hermes-vault-compatible) keeps the same plugin and tool, but adds a protected tab for Hermes’s native `browser_vault`. Arbitrary Python cannot control that tab.

**The Vault edition is not available through the catalog.** ByparrPlus is a `community` plugin. [Hermes only authorizes page backends](https://hermesagent.com/docs/developer-guide/browser-vault-plugin#browser-page-backends) bundled with Hermes or installed at a reviewed `verified` or `official` catalog pin. Installing a branch with `--ref` does not qualify. The separate branch is for operators who review and bundle it in their own Hermes build.

## What changed in 0.2.0
>>>>>>> main

See [build requirements](plugin/README.md#build-and-configuration), [private installation on Linux, upgrades and rollback](plugin/README.md#private-installation-on-linux) and [sign-in](plugin/README.md#sign-in-and-keep-browsing). Do not install a second plugin or change Hermes’s trust policy.

## Integration check

From this checkout, with the local ByparrPlus service running and the Hermes Python environment active:

```sh
hermes plugins validate ./plugin
python test_vault.py
```

The check uses a temporary Hermes profile and bundle, a generated test login and an intercepted form in Firefox. It checks native autofill, post-login navigation, output redaction, origin and transport restrictions, task isolation, Python routing and cleanup. It does not use an existing vault or contact a real login site.

## What this actually is (the honest version)

Three layers, built in the open:

1. **[invisible-playwright](https://github.com/oss-invisible/playwright)** — a fork of Playwright with a patched Firefox whose fingerprint resists automated-browser detection (the "spoofing"). It also ships a WebSocket server mode (`launch_server`) so the browser can be driven remotely.
2. **[Byparr](https://github.com/ThePhaseless/Byparr)** — an HTTP service around that browser, FlareSolverr-compatible: you give it a URL, it opens the page in the stealth browser, waits out / interacts with the browser-level challenge, and returns the content. It handles the *passive* class of Cloudflare checks (the ones a real browser passes by existing) and can extract Turnstile widget tokens server-side. It does **not** solve image captchas or reCAPTCHA — those stay human work.
3. **ByparrPlus (this fork, [anpicasso/ByparrPlus](https://github.com/anpicasso/ByparrPlus))** — our fork adding: document-status semantics, form POSTs through the solver session, one-shot `wait_for`/`evaluate` hooks on `/v1`, telemetry off, and the WebSocket control mode the plugin drives. It is proposed upstream as [PR #469](https://github.com/ThePhaseless/Byparr/pull/469) — if it merges, the plugin points at upstream Byparr; until then, this repo's build is the source.

The middleware replaces matching browser errors with a short pointer to `byparr_exec`. For `web_extract`, it first retries the URL through the configured service. This can send a requested URL to another machine. Use an instance you control, only on sites you are authorized to access.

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
      - "127.0.0.1:9223:9223"
    environment:
      BROWSER_WS_HOST: 0.0.0.0  # inside the container only; publish to host loopback above
      BROWSER_WS_PORT: "9223"        # BROWSER_WS_PATH defaults to `byparr`
    pids_limit: 2048
    shm_size: "1gb"
    tmpfs:
      - /tmp:exec,mode=1777,size=1G
```

This example is for a client running on the Docker host. Keep the container network private: the WebSocket is unauthenticated and grants full browser control. Do not expose it publicly. Check that the URL returned by `GET /ws_endpoint` is reachable from the execution backend for ordinary browsing. The Vault path requires the exact loopback endpoints on the Hermes host. A second container has its own loopback.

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

## Status

- Upstream Byparr PR: [#469](https://github.com/ThePhaseless/Byparr/pull/469) — open
- invisible-playwright null fix: [#667](https://github.com/oss-invisible/playwright/pull/667) — open, plugin unaffected either way (Python client)
- The fork tracks upstream: when #469's fate is decided, this README's build section updates to match.

MIT — see [LICENSE](LICENSE). Credits: shaped after the official Hermes [camofox](https://github.com/NousResearch/hermes-official-plugins) plugin (Nous Research, MIT); middleware pattern from [byparr-tools](https://github.com/apoapostolov/hermes-agent-awesome-plugins) by Apostol Apostolov (MIT).
