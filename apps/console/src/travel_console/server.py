"""FastAPI app for the admin console: the /admin/ page, its static assets and the read-only /admin/api
(admin_api.py core, platform_api.py for the Platform workspace, tenant_api.py for each supplier's workspace).

It reads the one database the voice-gateway writes (packages/travel-core owns the schema; apply it with
`uv run travel-core migrate`). `uv run console` serves it on 127.0.0.1:8765.
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from travel_core.env import load_env

load_env()  # the workspace .env, before admin_api reads ADMIN_* settings at import

from travel_core.db import create_pool, platform_tenant  # noqa: E402

from . import admin_api, auth, platform_api, tenant_api  # noqa: E402

# Sent on every response. API answers hold tenant data, so no cache may keep them; nothing may frame the console
# (clickjacking a settings switch); no referrer leaks a call id to another site.
_SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

ADMIN_DIR = Path(__file__).parent / "admin_static"


def create_app(database_url: str | None = None) -> FastAPI:
    import os

    dsn = database_url or os.environ.get("DATABASE_URL", "postgresql://localhost:5432/travel_voice")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with await create_pool(dsn) as pool:
            app.state.pool = pool
            # The platform account is the one tenants row with kind 'platform' (migration 004), looked up once.
            app.state.platform = await platform_tenant(pool) or "platform"
            yield

    # No /docs or /openapi.json: they would list every route to anyone, signed in or not.
    app = FastAPI(title="travel.voice.ai console", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(_SECURITY_HEADERS)
        if request.url.path.startswith("/admin/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    async def health():
        async with app.state.pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return {"ok": True}

    app.include_router(auth.router)
    app.include_router(admin_api.router)
    app.include_router(platform_api.router)
    app.include_router(tenant_api.router)

    @app.get("/", include_in_schema=False)
    @app.get("/admin", include_in_schema=False)
    def admin_redirect():
        return RedirectResponse("/admin/")

    # The page and its assets hold no data: the page shows the login form until /admin/api/auth/me answers, and every
    # byte of tenant data comes from /admin/api behind the session check.
    @app.get("/admin/", include_in_schema=False)
    def admin_index():
        return FileResponse(ADMIN_DIR / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/admin/static", StaticFiles(directory=ADMIN_DIR), name="admin-static")
    return app


app = create_app()


def main() -> None:
    import uvicorn

    uvicorn.run("travel_console.server:app", host="127.0.0.1", port=8765)
