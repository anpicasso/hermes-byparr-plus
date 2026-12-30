# ByparrPlus for Hermes — Vault edition

**Not installable through the Hermes plugin catalog.** This is `hermes-vault-compatible`, not [the standard release](https://github.com/anpicasso/hermes-byparr-plus/tree/main). The catalog lists the standard `community` edition only. This branch will not be submitted as a community catalog installation: [Hermes requires](https://hermesagent.com/docs/developer-guide/browser-vault-plugin#browser-page-backends) a bundled page backend or a `verified`/`official` catalog installation at its reviewed pin. A Git URL, local user plugin or `--ref` cannot authorize it. Registration fails if Hermes refuses the backend.

One plugin (`byparr-plus`), one Byparr tool (`byparr_exec`). Use `vault_action` from the first navigation for login and continue on the same protected tab after `browser_vault` fills the form. Use `code` for ordinary Playwright work **outside** the protected tab. The two paths do not share tabs, cookies or storage: unrestricted Python could intercept credentials even before a fill.

## Why Vault support lives on a separate branch

The catalog edition (`main`) runs `byparr_exec` through `execute_code`. It does **not** receive Vault credentials. The [hermes-vault-compatible branch](https://github.com/anpicasso/hermes-byparr-plus/tree/hermes-vault-compatible) keeps the same plugin and tool, but adds a protected tab for Hermes's native `browser_vault`. Arbitrary Python cannot control that tab.

## Build and configuration

1. Review and pin this branch. Include the contents of `plugin/` as `plugins/byparr-plus/` in your own trusted Hermes build (Hermes 1.0.4+ with the in-process `BrowserPageBackend` API, Python 3.11+, `playwright==1.61.0`). Do not install the `main` plugin alongside it. Enable the `code_execution` and browser tools, including native `browser_vault`.
2. Run a trusted local [ByparrPlus server](../README.md#installing-the-server-byparrplus-while-the-upstream-pr-is-open). Vault navigation pins discovery to `http://127.0.0.1:8191/ws_endpoint` and the upgrade to `ws://127.0.0.1:9223/byparr`; redirects are rejected. `server_url` and `BYPARR_PLUS_URL` affect only ordinary browsing and middleware. Keep both ports private. Disable protocol debugging, tracing and recording on both ends. Trust the host, driver, server and destination site; loopback is not a sandbox against local processes.
3. Enable the plugin in your profile, preserving existing entries. Protected tabs accept HTTPS URLs with lowercase hostnames and no embedded credentials or explicit ports. Hermes checks `goto` and `follow` destinations against its network policy. Each tab is bound to one origin at a time, and Vault only fills logins for the exact saved origin. No per-site setup is needed. When upgrading, remove `vault_allowed_origins`; this version ignores it.

```yaml
plugins:
  enabled: [byparr-plus]
```

## Private installation on Linux

For operators maintaining their own [trusted Hermes distribution](https://github.com/NousResearch/hermes-agent/issues/158512#issuecomment-7341672308). This example assumes Bash, a Git install at `~/.hermes/hermes-agent`, the default profile and a systemd user gateway. You are trusting this code with Vault fill scripts. Review both revisions first. **Never point `HERMES_BUNDLED_PLUGINS` at a user plugin directory or a development checkout.** It replaces the entire bundled plugin tree, including platform adapters.

From the root of a reviewed `hermes-vault-compatible` checkout, run the [integration check](../README.md#integration-check). Match the Hermes revision to `hermes --version`, then build a private, read-only package from the two committed trees (no working-tree files):

```bash
(
  set -euo pipefail
  umask 077
  core="$HOME/.hermes/hermes-agent"
  bundle="$HOME/.local/share/hermes-vault-bundle"
  hermes_rev=$(git -C "$core" rev-parse HEAD)
  plugin_rev=$(git rev-parse HEAD)
  printf 'Hermes: %s\nByparrPlus: %s\n' "$hermes_rev" "$plugin_rev"
  mkdir -p "$HOME/.local/share"
  mkdir "$bundle"
  git -C "$core" archive "$hermes_rev" plugins/ | tar -x -C "$bundle"
  test -d "$bundle/plugins/platforms" && test ! -e "$bundle/plugins/byparr-plus" || exit 1
  git archive --prefix=plugins/byparr-plus/ "$plugin_rev:plugin" | tar -x -C "$bundle"
  test -f "$bundle/plugins/byparr-plus/plugin.yaml"
  chmod -R a-w "$bundle"
)
```

Stop on any error. Keep the printed revisions. For the CLI, add this line to `~/.bashrc` and run it in the current shell:

```bash
export HERMES_BUNDLED_PLUGINS="$HOME/.local/share/hermes-vault-bundle/plugins"
```

For the gateway, run `systemctl --user edit --drop-in=byparr-vault.conf hermes-gateway.service` and save:

```ini
[Service]
Environment="HERMES_BUNDLED_PLUGINS=%h/.local/share/hermes-vault-bundle/plugins"
```

Merge the YAML above into `~/.hermes/config.yaml`, **keeping other enabled plugins**. Keep `plugins.isolation` at `in_process`. No new credential store is needed. A user copy overrides the packaged one, so back it up **outside** `plugins/`. Do not disable the shared `byparr-plus` ID.

```bash
if test -d ~/.hermes/plugins/byparr-plus; then
  mv -Tn ~/.hermes/plugins/byparr-plus ~/.hermes/byparr-plus.backup
fi
test ! -e ~/.hermes/plugins/byparr-plus && hermes plugins list --plain
```

Expect one `enabled  bundled  0.2.0+vault.4  byparr-plus` row. If the backup already existed and the user copy remains, stop and pick a new backup path. From a separate shell outside the gateway, run `hermes gateway restart`, then open a new session and check that `byparr_exec` offers `vault_action` before using Vault.

**Updates:** rebuild the complete package against each new Hermes revision in a fresh directory, test it, then switch both paths and restart. Do not update this edition with `hermes plugins update`. **Rollback:** remove only the added export and `byparr-vault.conf`, unset the variable, restore the backup to its original path if present, revert the added settings, run `systemctl --user daemon-reload` and restart the gateway.

## Sign in and keep browsing

Pass these arguments to **`byparr_exec`**, one call at a time, in the same task:

1. `{"vault_action":"goto","url":"https://login.example.org/sign-in"}` starts a fresh protected tab. Check the returned `origin` and form flags. `{"vault_action":"snapshot"}` shows redacted text, limited to button and link labels on detected sensitive forms. `{"vault_action":"status"}` returns flags only.
   `captcha_widget_visible` reports a visible reCAPTCHA frame, not whether it was solved. `captcha_error_visible` reports a visible CAPTCHA error without exposing the message. If verification is required, stop for human input instead of retrying the login.
2. Use Hermes’s native **`browser_vault`** with `action=list`, then `action=fill` with the matching handle. Hermes handles origin checks and approvals. Never put credentials or codes in `byparr_exec`. Filling does not submit.
3. When authorized, `{"vault_action":"click","text":"Sign in"}` clicks a button or link by exact accessible name. Check `snapshot` for success. Continue with `click` or `{"vault_action":"goto","url":"https://login.example.org/account"}` on the same tab. Do not retry submissions blindly.
4. `{"vault_action":"close"}` discards the tab. The turn-end hook, plugin unload and a 15-minute lifetime also bound the session. A disconnected tab must be closed before switching to `code`.

**Same-tab SSO:** Start on the service's sign-in link. If an action returns `redirect_origin`, reads, clicks and fills are paused. Verify the destination independently; close the tab if unexpected. For a known identity provider, use `{"vault_action":"follow","url":"https://login.example.org"}`. This confirms only the current landing origin, without navigating or replaying a callback. Check the form again before filling. On return, confirm the expected service origin the same way and verify sign-in with `snapshot`. Never pass a callback path, query or fragment to `follow`.

A live protected tab takes priority over the normal browser for native Vault operations on that task. Do not mix browser backends or run actions concurrently with a fill. The origin check is not a network firewall. Pop-ups are unsupported. Snapshot text can include personal account data. Do not send it to untrusted recipients.

## Ordinary browsing (no Vault access)

The execution backend also needs the Playwright client and a private route to ByparrPlus. Do not mix `code` or `timeout_s` with `vault_action`.

Pass this as `code` to `byparr_exec`:

```python
await goto("https://example.com")
print(await snapshot())
return {"title": await page.title(), "image": await screenshot("example.png")}
```

- `print()` goes to `output`; a JSON-serializable return value goes to `result`. Hermes keeps its own status, errors, output limits, redaction and spill metadata. A truncated large return may appear only in the output or spill file.
- Available: `asyncio`, raw Playwright `browser`, `context`, `page`, and async `goto`, `back`, `click`, `fill`, `press`, `snapshot`, `evaluate`, `screenshot`, `cookies`, `tabs`, `new_tab`, `wait_for`.
- The kernel reuses its event loop and browser connection for the session. A new connection is announced. Kernel reset, eviction, disconnect, backend changes or a remote one-shot runner can lose cookies and tabs. Hermes owns kernel shutdown; the Python path keeps no browser object in the gateway.
- `timeout_s` defaults to 180 seconds (positive, at most 1800). It bounds cooperative async work; Hermes’s own hard execution deadline still applies. Approval prompts may name `execute_code`.
- **Proxy (per-session egress):** the optional `proxy` argument (http(s) or socks5:// URL without credentials, query or fragment) makes this session's context egress through it — `browser.newContext(proxy=...)` on the shared Firefox, so different sessions/gateways can use different exits concurrently. Default comes from the plugin's `proxy` setting (Settings page or `~/.hermes/config.yaml` `plugins.entries.byparr-plus.settings.proxy`); env `BYPARR_PROXY_URL` overrides the config. ByparrPlus itself needs no proxy: pass none and the session goes direct. Changing a session's proxy recreates its context (cookies and tabs of that session are lost).

### Ordinary Python: security and data flow

The plugin sends the submitted source and bundled helpers through `ctx.dispatch_tool("execute_code", ...)` with the caller’s task/session identifiers and **no nested Hermes tools**. The cell keeps only basic path, home, locale, temporary-directory and OS runtime environment variables. The plugin does not forward the gateway environment. The backend receives the configured base URL; do not put secrets in it.

`screenshot()` writes bytes exclusively into a fresh private temporary directory **on the backend**. The optional `path` must be a plain PNG/JPEG filename, not a path. Directories, traversal and absolute paths are rejected. The plugin never opens a returned path on the gateway or transfers the file there.

These are helper constraints, not a Python jail. Raw Python and Playwright have the backend’s normal filesystem and network permissions. Local mode, even with a separate working directory, is not OS isolation. Use an isolated backend without sensitive mounts for untrusted scripts. Printed page text, cookies, and returned values can enter the model context and logs.

## Middleware and settings

`web_extract` error pages are retried once through `POST /v1` from the plugin, sending the target URL to ByparrPlus. If that also fails, the result points to `byparr_exec`. For `browser_exec` error pages and navigation failures, the middleware only suggests `byparr_exec`; it does not replay interactions. Matching errors are rewritten before reaching the model. Unexpected middleware errors leave the original result unchanged. Under `plugins.isolation: host`, Hermes may skip the middleware if it cannot proxy `next_call`.

| Key | Default | Meaning |
| --- | --- | --- |
| `server_url` | `http://127.0.0.1:8191` | Ordinary browser and middleware URL (`BYPARR_PLUS_URL` wins) |
| `auto_fallback` | `true` | web_extract retry |
| `nudge_on_errors` | `true` | browser_exec pointer |
| `max_result_chars` | `20000` | How much of a result is scanned |
| `max_pages_per_session` | `5` | The `new_tab` helper closes the oldest inactive tabs above this cap and reports them. |

## Credits

- Shape after the official [camofox](https://github.com/NousResearch/hermes-official-plugins) plugin, Nous Research (MIT).
- Middleware pattern derived from [byparr-tools](https://github.com/apoapostolov/hermes-agent-awesome-plugins) by Apostol Apostolov (MIT).

MIT — see [LICENSE](LICENSE).
