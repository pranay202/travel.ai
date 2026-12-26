"""FastAPI entrypoint: `uv run voice-gateway` (or `uvicorn voice_gateway.main:app`).

create_app() owns the process-wide pieces: one asyncpg pool on the shared database, one ToolGateway over the mock
airline (CONSTRAINTS #8: the demo never touches a real travel system), and the count of live calls the webhook
checks against max_concurrent_calls. Each /media WebSocket gets its own Bridge.
"""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from travel_core.db import create_pool, platform_tenant
from travel_core.delivery import courier
from travel_core.tools.gateway import ToolGateway
from travel_core.travel.mock import MockTravelBackend

from . import twiml
from .bridge import Bridge
from .config import Settings

# uvicorn only configures its own loggers; without this the bridge's INFO/WARNING lines never show up on a live call.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("voice_gateway.main")


class _TwilioWS:
    """Adapts FastAPI's WebSocket to the bridge's TwilioSocket interface."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws

    async def receive_text(self) -> str:
        return await self.ws.receive_text()

    async def send_text(self, data: str) -> None:
        await self.ws.send_text(data)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with await create_pool(settings.database_url) as pool:
            app.state.pool = pool
            app.state.gateway = ToolGateway(pool, MockTravelBackend(pool))
            # Traveller delivery (email / Telegram) runs beside the calls as background tasks when configured;
            # without SMTP_HOST or TELEGRAM_BOT_TOKEN, messages stay queued in the outbox.
            sender = courier.from_env(pool, await platform_tenant(pool) or "platform") if settings.delivery else None
            task = asyncio.create_task(sender.run()) if sender else None
            if sender:
                log.info("traveller delivery on: email=%s telegram=%s", sender.email is not None,
                         sender.telegram is not None)  # fmt: skip
            try:
                yield
            finally:
                if task:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

    app = FastAPI(title="travel.voice.ai voice-gateway", lifespan=lifespan)
    app.state.settings = settings
    app.state.active_calls = 0
    app.include_router(twiml.router)

    @app.get("/health")
    async def health() -> dict:
        async with app.state.pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return {
            "status": "ok",
            "active_calls": app.state.active_calls,
            "calls_enabled": settings.calls_enabled,
            "max_call_seconds": settings.max_call_seconds,
            "max_concurrent_calls": settings.max_concurrent_calls,
        }

    @app.websocket("/media")
    async def media(ws: WebSocket) -> None:
        await ws.accept()
        bridge = Bridge(_TwilioWS(ws), app.state.gateway, settings.deepgram_api_key, settings.twilio_auth_token,
                        settings.max_call_seconds, settings.deepgram_url)  # fmt: skip
        app.state.active_calls += 1
        try:
            await bridge.run()
        except WebSocketDisconnect:
            pass  # caller gone before the stream started
        except Exception:
            log.exception("call bridge failed")
        finally:
            app.state.active_calls -= 1
            try:
                await ws.close()
            except (RuntimeError, WebSocketDisconnect):
                pass  # already closed by Twilio

    return app


app = create_app()


def main() -> None:
    import uvicorn

    uvicorn.run("voice_gateway.main:app", host="127.0.0.1", port=8010)
