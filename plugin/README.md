# ByparrPlus for Hermes

`byparr_exec` drives a browser on your ByparrPlus instance. It takes Python as the body of an async function. In **0.2.0**, Hermes runs that Python through `execute_code` on the configured terminal backend, never inside the plugin or gateway process.

## Why Vault support lives on a separate branch

The catalog edition (`main`) runs `byparr_exec` through `execute_code`. It does **not** receive Vault credentials. The [hermes-vault-compatible branch](https://github.com/anpicasso/hermes-byparr-plus/tree/hermes-vault-compatible) keeps the same plugin and tool, but adds a protected tab for Hermes’s native `browser_vault`. Arbitrary Python cannot control that tab.

**The Vault edition is not available through the catalog.** ByparrPlus is a `community` plugin. [Hermes only authorizes page backends](https://hermesagent.com/docs/developer-guide/browser-vault-plugin#browser-page-backends) bundled with Hermes or installed at a reviewed `verified` or `official` catalog pin. Installing a branch with `--ref` does not qualify. The separate branch is for operators who review and bundle it in their own Hermes build.

## Install or upgrade

1. Run [ByparrPlus](https://github.com/anpicasso/ByparrPlus) with its WebSocket enabled. See the [deployment example](https://github.com/anpicasso/hermes-byparr-plus#installing-the-server-byparrplus-while-the-upstream-pr-is-open). Both endpoints must be private. The WebSocket has no authentication and grants browser control.
2. Use Hermes 1.0+ and enable **Code Execution** (`code_execution`) in `hermes tools`. It now includes `byparr_exec`; replace the old `byparr` toolset in explicit selections. Disabling `code_execution` removes both Python tools from the normal tool list. The HTTP middleware is separate.
3. Install and accept the dependency prompt. For a previous GitHub install, repeat the command with `--force`. Start a fresh session for the updated schema.

```bash
hermes plugins install anpicasso/hermes-byparr-plus/plugin
```

The plugin declares `playwright==1.61.0` for Hermes. No `playwright install` is needed: Firefox runs on the server. If `execute_code` uses another interpreter (project virtualenv, Docker or SSH), make the same **Python client** available there. A container running ByparrPlus is not the same thing as a container running Hermes’s terminal.

**Check from the execution backend:** `from playwright.async_api import async_playwright` must work, `GET /ws_endpoint` must be reachable at `server_url`, and its returned `wsEndpoint` must be reachable too. `127.0.0.1` refers to the machine or container executing the code. Use a trusted private route, not a public port. A missing dependency, a denied call or a failed connection is an error, not a reason to retry Python on the gateway.

## Using the tool

Pass this as `code` to `byparr_exec`:

```python
await goto("https://example.com")
print(await snapshot())
return {"title": await page.title(), "image": await screenshot("example.png")}
```

- `print()` goes to `output`; a JSON-serializable return value goes to `result`. Hermes keeps its own status, errors, output limits, redaction and spill metadata. A truncated large return may appear only in the output or spill file.
- Available: `asyncio`, raw Playwright `browser`, `context`, `page`, and async `goto`, `back`, `click`, `fill`, `press`, `snapshot`, `evaluate`, `screenshot`, `cookies`, `tabs`, `new_tab`, `wait_for`.
- The kernel reuses its event loop and browser connection for the session. A new connection is announced. Kernel reset, eviction, disconnect, backend changes or a remote one-shot runner can lose cookies and tabs. Hermes owns kernel shutdown; the plugin keeps no browser object in the gateway.
- `timeout_s` defaults to 180 seconds (positive, at most 1800). It bounds cooperative async work; Hermes’s own hard execution deadline still applies. Approval prompts may name `execute_code`.
- **Proxy (per-session egress):** the optional `proxy` argument (http(s) or socks5:// URL without credentials, query or fragment) makes this session's context egress through it — `browser.newContext(proxy=...)` on the shared Firefox, so different sessions/gateways can use different exits concurrently. Default comes from the plugin's `proxy` setting (Settings page or `~/.hermes/config.yaml` `plugins.entries.byparr-plus.settings.proxy`); env `BYPARR_PROXY_URL` overrides the config. ByparrPlus itself needs no proxy: pass none and the session goes direct. Changing a session's proxy recreates its context (cookies and tabs of that session are lost).

## Security and data flow

The plugin sends the submitted source and bundled helpers through `ctx.dispatch_tool("execute_code", ...)` with the caller’s task/session identifiers and **no nested Hermes tools**. The cell keeps only basic path, home, locale, temporary-directory and OS runtime environment variables. The plugin does not forward the gateway environment. The backend receives the configured base URL; do not put secrets in it.

`screenshot()` writes bytes exclusively into a fresh private temporary directory **on the backend**. The optional `path` must be a plain PNG/JPEG filename, not a path. Directories, traversal and absolute paths are rejected. The plugin never opens a returned path on the gateway or transfers the file there.

These are helper constraints, not a Python jail. Raw Python and Playwright have the backend’s normal filesystem and network permissions. Local mode, even with a separate working directory, is not OS isolation. Use an isolated backend without sensitive mounts for untrusted scripts. Printed page text, cookies, and returned values can enter the model context and logs.

## Middleware and settings

`web_extract` error pages are retried once through `POST /v1` from the plugin, sending the target URL to ByparrPlus. If that also fails, the result points to `byparr_exec`. For `browser_exec` error pages and navigation failures, the middleware only suggests `byparr_exec`; it does not replay interactions. Matching errors are rewritten before reaching the model. Unexpected middleware errors leave the original result unchanged. Under `plugins.isolation: host`, Hermes may skip the middleware if it cannot proxy `next_call`.

| Key | Default | Meaning |
| --- | --- | --- |
| `server_url` | `http://127.0.0.1:8191` | ByparrPlus base URL (`BYPARR_PLUS_URL` wins) |
| `auto_fallback` | `true` | web_extract retry |
| `nudge_on_errors` | `true` | browser_exec pointer |
| `max_result_chars` | `20000` | How much of a result is scanned |
| `max_pages_per_session` | `5` | The `new_tab` helper closes the oldest inactive tabs above this cap and reports them. |

## Credits

- Shape after the official [camofox](https://github.com/NousResearch/hermes-official-plugins) plugin, Nous Research (MIT).
- Middleware pattern derived from [byparr-tools](https://github.com/apoapostolov/hermes-agent-awesome-plugins) by Apostol Apostolov (MIT).

MIT — see [LICENSE](LICENSE).
