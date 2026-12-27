"""Run with Hermes's Python and local ByparrPlus. No public site or real account."""
import asyncio
import json
import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

SITE = "https://login.test"
LOOKALIKE = SITE + ".evil.test"
FORM = """<!doctype html><form onsubmit="event.preventDefault();
if (this.email.value === 'person@example.test' && this.password.value.length === 40)
  {sessionStorage.setItem('session','yes'); this.replaceWith('Signed in ' + this.password.value)}
else this.querySelector('.recaptcha-error').hidden = false">
<span class="recaptcha-error" hidden>Private verification message</span>
<div class="recaptcha-widget"><iframe srcdoc=""></iframe></div>
<input name=email type=email autocomplete=username>
<input name=password type=password autocomplete=current-password>
<button type=submit style='text-transform:uppercase'>Sign in</button></form>"""


async def reject_redirect(transport):
    async def redirect(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 302 Found\r\nLocation: ws://other.test/\r\n\r\n")
        await writer.drain()
        writer.close()

    host = transport.HOST
    async with await asyncio.start_server(redirect, host, 0) as upstream:
        with patch.object(transport, "WS_PORT", upstream.sockets[0].getsockname()[1]):
            async with await asyncio.start_server(transport._upgrade, host, 0) as server:
                reader, writer = await asyncio.open_connection(host, server.sockets[0].getsockname()[1])
                writer.write(b"GET /byparr HTTP/1.1\r\n\r\n")
                await writer.drain()
                assert await asyncio.wait_for(reader.read(), 3) == b""
                writer.close()


def run(root):
    home = root / "home"
    home.mkdir()
    bundle = root / "bundle"
    shutil.copytree(Path(__file__).parent / "plugin", bundle / "byparr-plus")
    os.environ.update(HERMES_HOME=str(home), HERMES_BUNDLED_PLUGINS=str(bundle))
    (home / "config.yaml").write_text("plugins:\n  enabled: [byparr-plus]\n")
    from hermes_constants import get_hermes_home
    from hermes_cli.plugins import PluginManager, PluginContext
    from hermes_cli.plugins_manifest import PluginManifest
    from agent.browser_page_registry import backend_for_task
    from agent import browser_page_registry
    from agent.vault_store import get_vault_store
    from playwright.async_api import Page
    import tools.browser_vault_tool  # Register the real browser_vault handler.
    from tools.registry import registry

    if get_hermes_home().resolve() != home.resolve():
        raise RuntimeError("Test profile is not isolated")
    manager = PluginManager(scope_key=str(home))
    manager.discover_and_load()
    assert registry.get_entry("byparr_exec") and not manager.failed_loads()
    [backend] = [p for p in getattr(browser_page_registry, "list_providers")() if p.name == "byparr-plus"]
    untrusted = PluginContext(PluginManifest(name="local-test", source="user"), manager)
    assert untrusted.register_browser_page_backend(backend) is None
    transport = sys.modules[type(backend).__module__.rsplit(".", 1)[0] + ".transport"]
    asyncio.run(reject_redirect(transport))
    goto = Page.goto

    async def local_form(page, url, **kwargs):
        async def serve(route):
            body = FORM
            if route.request.url == "https://app.test/start":
                body = f'<script>location.replace("{SITE}/login?state=private")</script>'
            elif route.request.url == SITE + "/login?state=private":
                body = FORM.replace("this.replaceWith('Signed in ' + this.password.value)",
                                    "location.replace('https://app.test/return?code=private')")
            elif route.request.url == "https://app.test/return?code=private":
                body = "<body>Welcome back</body>"
            elif route.request.url == SITE + "/account":
                body = "<body><script>if(sessionStorage.session==='yes') document.body.innerText='Members only'</script>"
            await route.fulfill(content_type="text/html", body=body)
        await page.route("**/*", serve)
        response = await goto(page, url, **kwargs)
        if url == "https://app.test/start":
            await page.wait_for_url(SITE + "/login?state=private", timeout=5000)
        return response

    password = secrets.token_hex(20)
    store = get_vault_store()
    login = {"identifier_type": "email", "identifier": "person@example.test", "password": password}
    for site in [SITE, LOOKALIKE]:
        store.add_item("login", "test", login, origin=site)

    def call(action, task="one", **args):
        raw = registry.dispatch("byparr_exec", {"vault_action": action, **args}, task_id=task)
        assert isinstance(raw, str)
        assert password not in raw
        return json.loads(raw)

    def vault(action, **args):
        raw = registry.dispatch("browser_vault", {"action": action, **args}, task_id="one")
        assert isinstance(raw, str)
        assert password not in raw
        return json.loads(raw)

    try:
        assert not backend.has_page("one")
        assert "error" in call("goto", task=None, url=SITE)
        for url in ["http://login.test", SITE + ":8443", SITE + "@other.test", SITE + "\\@other.test"]:
            assert "error" in call("goto", url=url)
        assert "error" in call("goto", url=SITE, code="anything")
        with patch.dict(os.environ, DEBUGP="1"):
            assert "error" in call("goto", url=SITE)
        public_dns = [(2, 1, 6, "", ("93.184.216.34", 443))]
        with patch.object(Page, "goto", local_form), patch("utils.url_safety._getaddrinfo", return_value=public_dns):
            assert call("goto", url="https://unlisted.test").get("origin") == "https://unlisted.test"
            assert call("close")["closed"]
            assert "network policy" in call("goto", url="https://metadata.google.internal")["error"]
            assert call("goto", url=SITE)["password_visible"]
            assert not registry.get_entry("byparr_page")
            assert "Sign in" in call("snapshot")["text"]
            assert "switching origins" in call("goto", url=LOOKALIKE)["error"]
            assert "error" in call("click", text="")
            assert "error" in call("snapshot", code="return await cookies()")
            assert "error" in call("snapshot", task="two")
            assert backend_for_task("one") is backend and backend_for_task("two") is None
            assert call("goto", task="two", url=SITE)["password_visible"]
            status = call("status", task="two")
            assert status["captcha_widget_visible"] and not status["captcha_error_visible"]
            assert call("click", task="two", text="Sign in")["captcha_error_visible"]
            blocked = call("snapshot", task="two")
            assert blocked["captcha_error_visible"] and blocked["text"] == "Sign in"
            assert not call("status")["captcha_error_visible"]
            for tab in backend.tabs.values():
                context = tab.page.context
                assert context.browser.contexts == [context]
            items = vault("list")
            assert items["success"], items
            handles = {item["origin"]: item["handle"] for item in items["items"]}
            refused = vault("fill", handle=handles[LOOKALIKE])
            assert not refused["success"] and "origin" in json.dumps(refused).lower(), refused
            filled = vault("fill", handle=handles[SITE])
            assert filled["success"] and filled["identifier_filled"], filled
            check = "document.querySelector('input[type=password]').value.length"
            assert backend.evaluate("one", check, secret=False) == len(password)
            assert backend.evaluate("two", check, secret=False) == 0
            assert call("snapshot")["text"] == "Sign in"
            with patch.object(PluginContext, "dispatch_tool", side_effect=AssertionError("Kernel access")) as dispatch:
                denied = registry.dispatch("byparr_exec", {"code": "return await cookies()"}, task_id="one")
                assert isinstance(denied, str) and "error" in json.loads(denied) and not dispatch.called
            status = call("click", text="Sign in")
            assert not status["password_visible"] and not status["captcha_widget_visible"]
            visible = call("snapshot")["text"]
            assert "Signed in" in visible and "redacted-vault-secret" in visible
            assert call("goto", url=SITE + "/account")["origin"] == SITE
            assert "Members only" in call("snapshot")["text"]
            assert call("status", task="two")["password_visible"]
            assert call("close")["closed"] and not backend.has_page("one")
            with patch.object(PluginContext, "dispatch_tool", return_value='{"status":"success"}') as dispatch:
                registry.dispatch("byparr_exec", {"code": "pass"}, task_id="one")
                assert dispatch.call_args.args[0] == "execute_code"
            manager.invoke_hook("on_session_end", task_id="two", session_id="test")
            assert not backend.tabs
            assert call("goto", url=SITE)["password_visible"]
            try:
                backend.evaluate("one", "1", secret=True)
            except RuntimeError:
                pass
            else:
                raise AssertionError("A new tab accepted a previous tab's inspection")
            assert call("close")["closed"]
            assert "error" in call("follow", url=SITE)
            pending = call("goto", url="https://app.test/start")
            assert pending["redirect_origin"] == SITE and "private" not in str(pending), pending
            assert "text" not in call("snapshot") and not vault("fill", handle=handles[SITE])["success"]
            assert "error" in call("follow", url=LOOKALIKE)
            assert "error" in call("follow", url=SITE + "/login")
            assert "network policy" in call("follow", url="https://metadata.google.internal")["error"]
            assert call("follow", url=SITE)["password_visible"]
            assert not vault("fill", handle=handles[LOOKALIKE])["success"]
            assert vault("fill", handle=handles[SITE])["success"]
            tab = backend.tabs["one"]
            assert backend.evaluate("one", "location.origin", secret=False) == SITE
            call("click", text=call("snapshot")["text"])
            tab.call(tab.page.wait_for_url, "https://app.test/return?code=private")
            pending = call("snapshot")
            assert pending["redirect_origin"] == "https://app.test" and "private" not in str(pending)
            assert "text" not in pending and call("follow", url="https://app.test")["origin"] == "https://app.test"
            try:
                backend.evaluate("one", "1", secret=True)
            except RuntimeError:
                pass
            else:
                raise AssertionError("Inspection survived an origin change")
            assert "Welcome back" in call("snapshot")["text"]
            assert not vault("fill", handle=handles[SITE])["success"]
    finally:
        manager.unload()
    assert not backend.tabs and backend_for_task("one") is None
    with patch("utils.url_safety._getaddrinfo", return_value=public_dns):
        assert "shut down" in backend.handle({"vault_action": "goto", "url": SITE}, task_id="one")
    print("PASS: byparr_exec, pinned transport, origin refusal, native fill, redaction, SSO round trip, authenticated navigation, task isolation, cleanup and Python routing")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory))
