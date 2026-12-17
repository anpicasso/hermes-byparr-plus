"""Pin both ByparrPlus discovery and the Playwright upgrade to loopback."""
import asyncio
import json
from contextlib import closing
from http.client import HTTPConnection

HOST = "127.0.0.1"
WS_PORT = 9223


def wake():
    # ByparrPlus starts the browser lazily. Never follow a Location or trust an advertised host.
    with closing(HTTPConnection(HOST, 8191, timeout=45)) as conn:
        conn.request("GET", "/ws_endpoint")
        response = conn.getresponse()
        if response.status != 200 or json.loads(response.read(4096))["wsEndpoint"] != f"ws://{HOST}:{WS_PORT}/byparr":
            raise ConnectionError("Unexpected ByparrPlus endpoint")


async def _copy(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()


async def _upgrade(reader, client):
    # Playwright 1.61 follows WS redirects unconditionally. Forward only a 101, then raw frames.
    server = None
    pumps = []
    try:
        async with asyncio.timeout(10):
            request = await reader.readuntil(b"\r\n\r\n")
            if not request.startswith(b"GET /byparr HTTP/1.1\r\n"):
                return
            upstream, server = await asyncio.open_connection(HOST, WS_PORT)
            server.write(request)
            await server.drain()
            response = await upstream.readuntil(b"\r\n\r\n")
            if not response.startswith(b"HTTP/1.1 101 "):
                return
            client.write(response)
            await client.drain()
        pumps = [asyncio.create_task(_copy(reader, server)), asyncio.create_task(_copy(upstream, client))]
        await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
    except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass  # The caller sees a closed transport; never echo protocol bytes.
    finally:
        client.close()
        if server:
            server.close()
        for pump in pumps:
            pump.cancel()
        await asyncio.gather(*pumps, return_exceptions=True)


async def connect(playwright):
    await asyncio.to_thread(wake)
    listener = await asyncio.start_server(_upgrade, HOST, 0)
    try:
        port = listener.sockets[0].getsockname()[1]
        return await playwright.firefox.connect(f"ws://{HOST}:{port}/byparr", timeout=12000)
    finally:
        # wait_closed() would also wait for the active browser to disconnect.
        listener.close()
