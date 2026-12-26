"""Signing in on the traveller page, and the account's own trips (rules in travel_core.travellers).

  POST /api/auth/code    {email}               -> {challenge}   a code goes to that address by email
  POST /api/auth/verify  {challenge, code}     -> account       sets the session cookie
  POST /api/auth/logout
  GET  /api/me                                 -> account or 401
  POST /api/me/name      {first_name, last_name} -> account     a new traveller, once
  GET  /api/trips                              -> {trips: [card]}
  POST /api/trips/{reference}/email            -> {sent}        the booking reference again, at most hourly per trip

The cookie holds only an opaque random token. Every POST needs our own header and Origin, so another site cannot make
the browser act for a signed-in traveller.
"""

import logging
import time
import unicodedata
from collections import deque
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, status
from pydantic import BaseModel, Field

from travel_core import travellers
from travel_core.db import tenant_tx
from travel_core.delivery import store
from travel_core.delivery.contacts import normalize_email
from travel_core.tools.trip_tools import trip_dict
from travel_core.travel.backend import TravelError
from travel_core.travellers import CODE_TTL, SESSION_LIFETIME, Account, CodeRefused, TooManyCodes

from .cards import card_for

log = logging.getLogger("traveller_web.account")

COOKIE = "tv_traveller"
HEADER = "x-traveller"
HOUR_S = 3600


class HourlyLimit:
    """At most `most` events per key per hour. In memory: one process serves the page."""

    def __init__(self, most: int):
        self._most = most
        self._seen: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        """Count one event and say whether it fits. An event over the limit is not counted."""
        now = time.monotonic()
        self._seen = {k: d for k, d in self._seen.items() if now - d[-1] < HOUR_S}
        mine = self._seen.get(key, deque())
        while mine and now - mine[0] >= HOUR_S:
            mine.popleft()
        if len(mine) >= self._most:
            return False
        mine.append(now)
        self._seen[key] = mine
        return True


def same_origin(connection: Request | WebSocket) -> bool:
    """Browsers always send Origin on a POST and on a WebSocket, so only our own page may do either."""
    return urlsplit(connection.headers.get("origin", "")).netloc == connection.headers.get("host", "-")


async def current(connection: Request | WebSocket) -> Account | None:
    state = connection.app.state
    return await travellers.session_account(state.pool, state.tenant_id, connection.cookies.get(COOKIE))


async def signed_in(request: Request) -> Account:
    account = await current(request)
    if account is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue.")
    return account


def own_page(request: Request) -> None:
    if request.headers.get(HEADER) != "1" or not same_origin(request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This request did not come from our page.")


SignedIn = Annotated[Account, Depends(signed_in)]
router = APIRouter(prefix="/api")


class Email(BaseModel):
    email: str = Field(max_length=254)


class Code(BaseModel):
    challenge: UUID
    code: str = Field(min_length=1, max_length=60)


class Name(BaseModel):
    first_name: str = Field(max_length=40)
    last_name: str = Field(max_length=40)


def _me(account: Account) -> dict:
    return {"email": account.email, "first_name": account.first_name, "last_name": account.last_name,
            "needs_name": account.needs_name}  # fmt: skip


@router.post("/auth/code", dependencies=[Depends(own_page)])
async def send_code(body: Email, request: Request) -> dict:
    """The answer never says whether the address has an account."""
    state = request.app.state
    try:
        email = normalize_email(body.email)
    except TravelError:
        raise HTTPException(422, "That does not look like an email address. Check it and try again.") from None
    if state.email is None:
        log.error("SMTP_HOST is not set: nobody can sign in")
        raise HTTPException(503, "Sign-in is not available right now. Please try again later.")
    if not state.allowlist.allows(email):  # a test installation: better said than a code that never arrives
        raise HTTPException(403, "This is a test version, and only invited email addresses can sign in.")
    if not state.code_limit.allow(request.client.host if request.client else "unknown"):
        raise HTTPException(429, "Too many codes were asked for. Please try again in an hour.")
    try:
        challenge, code = await travellers.request_code(state.pool, state.tenant_id, email)
    except TooManyCodes:
        raise HTTPException(429, "Too many codes were sent to this address. Please try again later.") from None
    try:
        await state.email.send(email, "Your sign-in code", _code_body(code))
    except Exception as e:  # by type only: the message can hold the address
        log.warning("sign-in code not sent: %s", type(e).__name__)
        raise HTTPException(502, "We could not send the email. Please try again in a minute.") from None
    return {"challenge": challenge}


@router.post("/auth/verify", dependencies=[Depends(own_page)])
async def verify(body: Code, request: Request, response: Response) -> dict:
    state = request.app.state
    try:
        token = await travellers.verify_code(state.pool, state.tenant_id, str(body.challenge), body.code)
    except CodeRefused as e:
        if e.reason == "wrong":
            raise HTTPException(400, "That code is not right. Check the email and try again.") from None
        raise HTTPException(410, "That code no longer works. Ask for a new one.") from None
    response.set_cookie(COOKIE, token, max_age=int(SESSION_LIFETIME.total_seconds()), httponly=True,
                        samesite="strict", secure=request.url.scheme == "https", path="/")  # fmt: skip
    return _me(await travellers.session_account(state.pool, state.tenant_id, token))


@router.post("/auth/logout", dependencies=[Depends(own_page)])
async def logout(request: Request, response: Response) -> dict:
    await travellers.revoke(request.app.state.pool, request.app.state.tenant_id, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
async def me(account: SignedIn) -> dict:
    return _me(account)


@router.post("/me/name", dependencies=[Depends(own_page)])
async def set_name(body: Name, request: Request, account: SignedIn) -> dict:
    first, last = _clean_name(body.first_name), _clean_name(body.last_name)
    if not first or not last:
        raise HTTPException(422, "Enter your first and last name, using letters only.")
    state = request.app.state
    await travellers.set_name(state.pool, state.tenant_id, account, first, last)
    return _me(await signed_in(request))


@router.get("/trips")
async def trips(request: Request, account: SignedIn) -> dict:
    found = await travellers.trips(request.app.state.pool, request.app.state.tenant_id, account)
    return {"trips": [card_for("find_booking", {"trip": trip_dict(t)}) for t in found]}


@router.post("/trips/{reference}/email", dependencies=[Depends(own_page)])
async def email_trip(reference: str, request: Request, account: SignedIn) -> dict:
    state = request.app.state
    if reference not in {t.reference for t in await travellers.trips(state.pool, state.tenant_id, account)}:
        raise HTTPException(404, "That trip is not in your account.")
    async with tenant_tx(state.pool, state.tenant_id) as conn:
        sent = await store.email_trip(conn, state.tenant_id, reference, again=f"web:{datetime.now(UTC):%Y%m%d%H}")
    if not sent:
        raise HTTPException(409, "No confirmed email is on file for this trip.")
    return {"sent": True}


def _clean_name(raw: str) -> str | None:
    """Letters of any script, with spaces, hyphens, apostrophes and full stops between them. The name goes into Dora's
    prompt and into emails, so nothing else gets in."""
    name = " ".join(unicodedata.normalize("NFC", raw).replace("\u2019", "'").split())
    ok = any(ch.isalpha() for ch in name) and all(
        ch in " -'." or unicodedata.category(ch)[0] in "LM" for ch in name
    )  # fmt: skip
    return name if ok else None


def _code_body(code: str) -> str:
    minutes = int(CODE_TTL.total_seconds() // 60)
    return (
        f"Your sign-in code is: {code}\n\n"
        f"Enter it on the page where you asked for it. It works once, for {minutes} minutes.\n\n"
        "If you did not ask for this, ignore this email. Nobody can sign in without the code, so do not share it.\n\n"
        f"{store.BRAND}"
    )
