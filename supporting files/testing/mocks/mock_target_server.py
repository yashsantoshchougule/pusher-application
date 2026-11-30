"""Loopback-only HTTP fixture with a stable response and observed concurrency."""

import asyncio
from contextlib import asynccontextmanager
import socket

from aiohttp import web


@asynccontextmanager
async def synthetic_target():
    counters = {"current": 0, "peak": 0, "requests": 0}
    app = web.Application()

    async def measured_response(_request):
        counters["current"] += 1
        counters["peak"] = max(counters["current"], counters["peak"])
        counters["requests"] += 1
        try:
            await asyncio.sleep(0.2)
            return web.Response(body=b"pusher benchmark fixture")
        finally:
            counters["current"] -= 1

    app.router.add_get("/fixture", measured_response)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
    await runner.setup()
    listener = socket.socket()
    try:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        await web.SockSite(runner, listener, backlog=4096).start()
        yield f"http://127.0.0.1:{port}", counters
    finally:
        await runner.cleanup()
        listener.close()
