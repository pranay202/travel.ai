"""Console sign-in and the per-request access checks (spec 2026-12-26 RBAC §1).

Who calls what:
  browser (login form in index.html) -> POST /admin/api/auth/login -> travel_core.access.login -> session cookie
  every /admin/api/* router          -> Depends(principal)        -> access.session_principal(cookie) or 401
  platform_api router                -> Depends(require_platform)  -> 403 for a tenant user
  admin_api.supplier_id              -> Principal.tenant_id        -> a tenant user may only name their own tenant
  state-changing routes              -> Depends(csrf)              -> X-Console header + same-origin Origin

The cookie holds only an opaque random token; role and tenant are read from the database on every request, so a
cookie can never carry or forge a role.
"""

import os
import time
from collections import deque
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from travel_core import access
from travel_core.access import Principal

COOKIE = "tv_session"
CSRF_HEADER = "x-console"
# In-memory per-address limit on login attempts, on top of the per-account lockout in the database: slows a spray of
# many emails from one address. One process serves the console, so memory is enough.
LOGIN_WINDOW_S = 600
LOGIN_ATTEMPTS_PER_WINDOW = 20
_attempts: dict[str, deque] = {}


def _secure_cookies(request: Request) -> bool:
    return request.url.scheme == "https" or os.environ.get("CONSOLE_SECURE_COOKIES") == "1"


async def principal(request: Request) -> Principal:
    """The signed-in user, or 401. Cached on the request so several dependencies share one lookup."""
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        return cached
    found = await access.session_principal(request.app.state.pool, request.cookies.get(COOKIE))
    if found is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue.")
    request.state.principal = found
    return found


async def require_platform(p: Principal = Depends(principal)) -> Principal:
    if not p.is_platform:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This page is for the platform admin.")
    return p


def csrf(request: Request) -> None:
    """A cross-site page can make the browser send the cookie (SameSite=Strict already stops most of that), but it
    cannot add a custom header without a CORS preflight we never grant, and its Origin is not ours."""
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing the console header.")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cross-origin request refused.")


def _rate_limited(address: str) -> bool:
    """True when this address already failed LOGIN_ATTEMPTS_PER_WINDOW times in the window. Only failures count
    (_failed), so people signing in correctly behind one office address never lock each other out."""
    now = time.monotonic()
    seen = _attempts.setdefault(address, deque())
    while seen and now - seen[0] > LOGIN_WINDOW_S:
        seen.popleft()
    return len(seen) >= LOGIN_ATTEMPTS_PER_WINDOW


def _failed(address: str) -> None:
    _attempts.setdefault(address, deque()).append(time.monotonic())


router = APIRouter(prefix="/admin/api/auth")


class Credentials(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


def me_dict(p: Principal) -> dict:
    return {"email": p.email, "name": p.name, "role": p.role, "tenant_id": p.tenant_id}


@router.post("/login", dependencies=[Depends(csrf)])
async def login(body: Credentials, request: Request, response: Response):
    address = request.client.host if request.client else "unknown"
    if _rate_limited(address):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many sign-in attempts. Try again later.")
    try:
        token, p = await access.login(request.app.state.pool, body.email, body.password)
    except access.LoginRefused:
        _failed(address)
        # One answer for unknown email, wrong password, locked and disabled: nothing to learn from it.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password not accepted.") from None
    response.set_cookie(COOKIE, token, max_age=int(access.SESSION_LIFETIME.total_seconds()), httponly=True,
                        samesite="strict", secure=_secure_cookies(request), path="/admin")  # fmt: skip
    return me_dict(p)


@router.post("/logout", dependencies=[Depends(csrf)])
async def logout(request: Request, response: Response):
    await access.revoke(request.app.state.pool, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/admin")
    return {"ok": True}


@router.get("/me")
async def me(p: Principal = Depends(principal)):
    return me_dict(p)
