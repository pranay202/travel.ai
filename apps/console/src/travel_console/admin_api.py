"""Read-only JSON API behind the admin console: the shared core, mounted by server.py at /admin/api.

Flow: browser -> /admin/ (index.html: login form until /auth/me answers) -> static JS fetches /admin/api/* ->
  auth           /admin/api/auth/*                login, logout, me; the principal behind every other route
  admin_api      workspace (the platform and its suppliers, for the switcher), status (gateway + live calls)
  platform_api   /admin/api/platform/*            the Platform workspace (platform_admin only)
  tenant_api     /admin/api/tenant/{tenant_id}/*  one supplier's workspace (platform_admin, or that tenant's user)
-> Reader.tx -> travel_core.db.tenant_tx -> the one Postgres database. Nothing here writes travel data.

RBAC (spec 2026-12-26 RBAC): two roles. A platform_admin sees everything and every read of a supplier is audited with
their user id. A tenant_user is pinned to the tenant on their user row: any other tenant id in a URL answers 404, and
platform routes answer 403. RLS stays the second wall: each query still runs in one tenant's transaction.

Tenancy (CONSTRAINTS #2, spec 2026-12-26 approach A): every query runs inside ONE tenant's RLS transaction. The
platform pages loop over tenants (the platform account, then each supplier) and merge in Python; no query ever sees
two tenants' rows. Each request that reads a supplier's rows writes one platform_reads row in that supplier's
tenant: the audit the platform super-admin path owes. A tenant URL may only name one of the platform's own suppliers
(its travel_suppliers rows), so a URL can never reach an arbitrary tenant.

Dates: every page takes from / to (YYYY-MM-DD, inclusive, days in ADMIN_TZ; both empty = all time) and every list
takes limit (at most 100) / offset and returns {total, items}. Money is stored in paise and returned in rupees.
"""

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from travel_core.access import Principal
from travel_core.db import tenant_tx
from travel_core.tools.gateway import FAULT_STATUSES
from travel_core.voice.settings import GREETINGS, VoiceConfig

from .auth import principal, require_platform

TZ_NAME = os.environ.get("ADMIN_TZ", "Asia/Kolkata")
TZ = ZoneInfo(TZ_NAME)
GATEWAY_URL = os.environ.get("VOICE_GATEWAY_URL", "http://127.0.0.1:8010")
FAULTS = list(FAULT_STATUSES)
DATE = r"^(\d{4}-\d{2}-\d{2})?$"
MAX_SERIES_DAYS = 366  # "All time" charts stop a year back

router = APIRouter(prefix="/admin/api", dependencies=[Depends(principal)])


# --- values ---


def plain(v):
    """JSON-ready value: datetimes as ISO strings, Decimals and UUIDs unwrapped."""
    if isinstance(v, datetime | date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, uuid.UUID) or type(v).__name__ == "UUID":
        return str(v)
    return v


def row(r) -> dict | None:
    return None if r is None else {k: plain(v) for k, v in r.items()}


def rupees(paise) -> float:
    return round(float(paise or 0) / 100, 2)


def parse_uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(404, f"{what} not found") from None


# --- period and page (every page, every list) ---


@dataclass(frozen=True)
class Period:
    first: date | None  # inclusive, local day; None = from the beginning
    last: date | None  # inclusive, local day; None = up to today

    @property
    def start(self) -> datetime | None:
        return datetime.combine(self.first, time(), TZ) if self.first else None

    @property
    def end(self) -> datetime | None:
        return datetime.combine(self.last + timedelta(days=1), time(), TZ) if self.last else None

    def days(self, earliest: date | None) -> list[date]:
        """The chart's days: the range, or for "All time" from the earliest data (at most a year back)."""
        today = datetime.now(TZ).date()
        last = self.last or today
        first = self.first or max(earliest or last, last - timedelta(days=MAX_SERIES_DAYS - 1))
        return [first + timedelta(days=i) for i in range((last - first).days + 1)]

    def previous(self) -> "Period | None":
        """The period of the same length just before, for the change shown on each tile (None for All time)."""
        if not self.first:
            return None
        n = ((self.last or datetime.now(TZ).date()) - self.first).days + 1
        return Period(self.first - timedelta(days=n), self.first - timedelta(days=1))


def period(from_: str = Query("", alias="from", pattern=DATE), to: str = Query("", pattern=DATE)) -> Period:
    first = date.fromisoformat(from_) if from_ else None
    last = date.fromisoformat(to) if to else None
    if first and last and last < first:
        first, last = last, first
    return Period(first, last)


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int


def page(limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0)) -> Page:
    return Page(limit, offset)


def in_range(column: str, first_arg: int) -> str:
    """SQL condition for a timestamptz column inside the period passed as ($first_arg, $first_arg + 1)."""
    a, b = f"${first_arg}", f"${first_arg + 1}"
    return f"({a}::timestamptz IS NULL OR {column} >= {a}) AND ({b}::timestamptz IS NULL OR {column} < {b})"


# --- the one way to read: one tenant per transaction, supplier reads audited ---


class Reader:
    """The only way the console reads. Each call is one tenant's RLS transaction.

    A platform admin may read the platform and its suppliers; each request that reads a supplier leaves one
    platform_reads row there naming the admin (actor). A tenant user may read only their own tenant (checked here
    as well as in supplier_id, so a future route that forgets the dependency still cannot cross tenants) and leaves
    no platform_reads row: reading your own data is not a platform read."""

    def __init__(self, request: Request, who: Principal):
        self.pool = request.app.state.pool
        self.platform: str = request.app.state.platform
        self.who = who
        self.endpoint = request.url.path[:200]
        self._audited: set[str] = set()
        self._suppliers: dict[str, list[str]] | None = None

    @asynccontextmanager
    async def tx(self, tenant_id: str) -> AsyncIterator:
        if not self.who.is_platform and tenant_id != self.who.tenant_id:
            raise HTTPException(404, "tenant not found")
        async with tenant_tx(self.pool, tenant_id) as conn:
            if self.who.is_platform and tenant_id != self.platform and tenant_id not in self._audited:
                await conn.execute(
                    "INSERT INTO platform_reads (tenant_id, endpoint, actor) VALUES ($1, $2, $3::uuid)",
                    tenant_id, self.endpoint, self.who.user_id,
                )  # fmt: skip
                self._audited.add(tenant_id)
            yield conn

    async def all(self, tenant_id: str, sql: str, *args) -> list[dict]:
        async with self.tx(tenant_id) as conn:
            return [row(r) for r in await conn.fetch(sql, *args)]

    async def one(self, tenant_id: str, sql: str, *args) -> dict | None:
        async with self.tx(tenant_id) as conn:
            return row(await conn.fetchrow(sql, *args))

    async def suppliers(self) -> dict[str, list[str]]:
        """The platform's own supplier list (its travel_suppliers rows): tenant id -> item kinds, sorted by id.

        For a tenant user, only their own entry (or nothing, if the platform no longer sells for them). The lookup
        itself reads the platform's rows server-side (platform_setting); none of them reach a tenant user."""
        if self._suppliers is None:
            rows = await self.platform_setting("""SELECT supplier_tenant_id AS t, array_agg(kind ORDER BY kind) AS kinds
                                                  FROM travel_suppliers GROUP BY 1 ORDER BY 1""")  # fmt: skip
            found = {r["t"]: r["kinds"] for r in rows}
            if not self.who.is_platform:
                found = {t: k for t, k in found.items() if t == self.who.tenant_id}
            self._suppliers = found
        return self._suppliers

    async def platform_setting(self, sql: str, *args) -> list[dict]:
        """A server-side read of the platform's own configuration (supplier list, sharing switches) for deciding
        what a request may see. Never returned as-is to a tenant user; callers pass on only the decision."""
        async with tenant_tx(self.pool, self.platform) as conn:
            return [row(r) for r in await conn.fetch(sql, *args)]

    async def shares_excerpts(self, tenant_id: str) -> bool:
        rows = await self.platform_setting(
            "SELECT share_excerpts FROM partner_settings WHERE supplier_tenant_id = $1", tenant_id
        )
        return bool(rows and rows[0]["share_excerpts"])


def reader(request: Request, who: Principal = Depends(principal)) -> Reader:
    return Reader(request, who)


async def supplier_id(tenant_id: str, r: Reader = Depends(reader)) -> str:
    """A tenant URL names one of the platform's suppliers or nothing (404): never an arbitrary tenant. For a tenant
    user, suppliers() holds only their own tenant, so any other id (a real supplier included) is the same 404: a
    tenant user cannot even learn which other tenants exist."""
    if tenant_id not in await r.suppliers():
        raise HTTPException(404, "tenant not found")
    return tenant_id


async def tenant_name(r: Reader, tenant_id: str) -> str:
    t = await r.one(tenant_id, "SELECT name FROM tenants")
    return t["name"] if t else tenant_id


# --- workspace, status ---


async def gateway_health() -> dict:
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            res = await client.get(f"{GATEWAY_URL}/health")
        return {"ok": res.status_code == 200, "detail": res.json() if res.status_code == 200 else res.status_code}
    except Exception as e:  # down, refused or slow: the console shows it as offline
        return {"ok": False, "detail": type(e).__name__}


async def platform_workspace(r: Reader, gateway: dict | None = None) -> dict:
    """The platform account and Dora as the voice-gateway runs them: read from the same tables and code."""
    t = await r.one(r.platform, """SELECT t.tenant_id, t.name, t.agent_name, t.voice,
                                          coalesce((SELECT array_agg(e164 ORDER BY e164) FROM tenant_numbers), '{}')
                                              AS numbers
                                   FROM tenants t""")  # fmt: skip
    t = t or {"tenant_id": r.platform, "name": r.platform, "agent_name": "Dora", "voice": "", "numbers": []}
    voice = VoiceConfig()
    gateway = gateway if gateway is not None else await gateway_health()
    caps = gateway["detail"] if gateway["ok"] else {}  # the gateway reports its own call caps on /health
    return {
        **t,
        "agent": t["agent_name"],
        "currency": "INR",  # every tenant prices in INR (H-026)
        "stt": f"Deepgram {voice.listen_model}",
        "llm": " → ".join(f"{kind} {model}" for kind, model in voice.think_models) + " (via Deepgram)",
        "greeting": GREETINGS["inbound"].format(agent_name=t["agent_name"], company=t["name"]),
        "max_call_seconds": caps.get("max_call_seconds"),
        "max_concurrent_calls": caps.get("max_concurrent_calls"),
        "timezone": TZ_NAME,
    }


@router.get("/workspace")
async def workspace(r: Reader = Depends(reader)):
    """For the switcher: the platform, then one entry per supplier (names read in each supplier's own tenant).

    A tenant user gets only their own entry and no platform details (numbers, models, caps, greeting)."""
    suppliers = [{"tenant_id": tid, "name": await tenant_name(r, tid), "kinds": kinds}
                 for tid, kinds in (await r.suppliers()).items()]  # fmt: skip
    me = {"role": r.who.role, "email": r.who.email, "tenant_id": r.who.tenant_id}
    if not r.who.is_platform:
        return {"me": me, "name": "travel.voice.ai", "currency": "INR", "timezone": TZ_NAME, "suppliers": suppliers}
    return {**await platform_workspace(r), "suppliers": suppliers, "me": me}


LIVE = "c.ended_at IS NULL AND c.started_at > now() - interval '15 minutes'"


@router.get("/status", dependencies=[Depends(require_platform)])
async def status_(r: Reader = Depends(reader)):
    """Polled by the sidebar every 30 s: is the gateway up, and how many calls are live right now."""
    live = await r.one(r.platform, f"SELECT count(*) AS n FROM conversations c WHERE {LIVE}")
    return {"gateway": await gateway_health(), "calls_live": live["n"] if live else 0}
