"""FastAPI entrypoint: `uv run traveller` serves the "Talk to Dora" page on 127.0.0.1:8020.

A separate app from the console (staff only) and from voice-gateway (Twilio only): this one is meant for travellers.
They sign in with a code sent by email (account.py), talk to Dora over the /talk WebSocket (talk.py), and see their own
trips. It has no admin routes and no supplier data.

Opening a conversation costs Deepgram credit, so /talk refuses other sites' pages (Origin), unknown host names, anyone
not signed in, and anything above the caps in config.py before the voice agent is contacted.

While it runs it also delivers queued emails (booking confirmations), so web bookings do not depend on voice-gateway.
"""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from travel_core import travellers
from travel_core.db import create_pool, platform_tenant
from travel_core.delivery.courier import Allowlist, Courier, EmailSender, smtp_from_env
from travel_core.tools.gateway import ToolGateway
from travel_core.travel.mock import MockTravelBackend

from . import account
from .account import HourlyLimit, same_origin
from .config import Settings
from .talk import Talk

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("traveller_web.main")

STATIC = Path(__file__).parent / "static"
MAX_FRAME_BYTES = 64 * 1024  # a microphone frame is about 2 KB
_SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


class Limits:
    """Who may start a conversation now. In memory: one process serves the page."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._starts = HourlyLimit(settings.web_sessions_per_hour)
        self.active = 0

    def refusal(self, address: str) -> str | None:
        """Take a place and return None, or say why not. No await in here, so two arrivals cannot share a place."""
        s = self._settings
        if not s.web_talk_enabled:
            return "Dora is not taking conversations right now. Please try again later."
        if not s.deepgram_api_key:
            log.error("DEEPGRAM_API_KEY is not set: every conversation is refused")
            return "Dora is not available right now. Please try again later."
        if self.active >= s.web_max_sessions:
            return "Dora is talking to other travellers. Please try again in a few minutes."
        if not self._starts.allow(address):
            return "You have started many conversations in the last hour. Please try again later."
        self.active += 1
        return None


async def _close(ws: WebSocket, last: dict | None = None) -> None:
    """Close the socket, after one last message if given. The traveller may have left already, which is fine."""
    try:
        if last:
            await ws.send_json(last)
        await ws.close()
    except (RuntimeError, WebSocketDisconnect):
        pass


def create_app(settings: Settings | None = None, email: EmailSender | None = None) -> FastAPI:
    """email sends sign-in codes and queued messages. It is passed in, never read from the environment here, so a test
    can not send real mail by accident; without it nobody can sign in."""
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with await create_pool(settings.database_url) as pool:
            app.state.pool = pool
            app.state.gateway = ToolGateway(pool, MockTravelBackend(pool))
            app.state.tenant_id = await platform_tenant(pool) or "platform"
            if email is None:
                log.warning("SMTP is not configured: nobody can sign in")
                yield
                return
            # Email only: voice-gateway may be polling Telegram, which allows one poller.
            courier = Courier(pool, app.state.tenant_id, email, None, app.state.allowlist, only="email")
            sending = asyncio.create_task(courier.run())
            yield
            sending.cancel()
            with suppress(asyncio.CancelledError):
                await sending

    app = FastAPI(title="travel.voice.ai", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.limits = Limits(settings)
    app.state.email = email
    app.state.allowlist = Allowlist.parse(settings.delivery_allowlist)
    app.state.code_limit = HourlyLimit(settings.web_codes_per_hour)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(_SECURITY_HEADERS)
        return response

    @app.get("/health")
    async def health() -> dict:
        async with app.state.pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return {"status": "ok", "active_sessions": app.state.limits.active}

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.websocket("/talk")
    async def talk(ws: WebSocket) -> None:
        if not same_origin(ws):
            await ws.close(code=1008)
            return
        await ws.accept()
        traveller = await account.current(ws)
        if traveller is None or traveller.needs_name:
            await _close(ws, {"type": "refused", "reason": "sign_in", "message": "Sign in to talk to Dora."})
            return
        trips = await travellers.trips(app.state.pool, app.state.tenant_id, traveller)
        limits: Limits = app.state.limits
        if refusal := limits.refusal(ws.client.host if ws.client else "unknown"):
            await _close(ws, {"type": "refused", "message": refusal})
            return
        conversation = Talk(ws, app.state.gateway, app.state.tenant_id, traveller, trips,
                            settings.deepgram_api_key, settings.deepgram_url,
                            settings.web_max_session_seconds)  # fmt: skip
        try:
            await conversation.run()
        except Exception:
            log.exception("web conversation failed")
            await conversation.send({"type": "ended", "reason": "error"})
        finally:
            limits.active -= 1
            await _close(ws)

    app.include_router(account.router)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def main() -> None:
    import uvicorn

    settings = Settings()  # loads .env, which smtp_from_env reads too
    uvicorn.run(create_app(settings, smtp_from_env()), host="127.0.0.1", port=8020, ws_max_size=MAX_FRAME_BYTES)
