"""Console RBAC over HTTP (spec 2026-12-26 RBAC §1-2, dangers 1-7): who may open which route, what ends a session,
the login lockout and rate limit, CSRF, cookie flags, security headers, and the excerpt switch.

Two signed-in clients: a platform admin and a Lumen tenant user. Runs on the shared test database with the seed and
demo history written once for the module (like test_admin_api.py).
"""

import asyncio
import json
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from travel_console import admin_api, auth
from travel_console.server import create_app
from travel_core import access, demo_history
from travel_core.db import tenant_tx
from travel_core.testing import PASSWORD, ensure_user, login_as
from travel_core.tools.gateway import ToolGateway
from travel_core.travel.mock import MockTravelBackend

ADMIN, LUMEN = "admin@platform.test", "staff@lumen.test"
OTHER_TENANTS = ["skyline", "roadway", "platform", "nobody"]
TENANT_PAGES = ["overview", "calls", "reservations", "flights"]
PLATFORM_PAGES = ["overview", "calls", "tenants", "bookings", "customers", "dora", "actions", "system", "sharing"]
OUT = (date.today() + timedelta(days=14)).isoformat()


@pytest.fixture(scope="module")
async def history(dsn, pool):
    await MockTravelBackend(pool).seed()
    return await demo_history.generate(pool, seed=5)


@pytest.fixture
async def app(dsn, history, pool, monkeypatch):
    """A factory: each TestClient runs its own event loop, so each gets its own app (and pool) to avoid sharing
    asyncpg connections across loops. All of them read the same database."""
    monkeypatch.setattr(admin_api, "GATEWAY_URL", "http://127.0.0.1:9")
    auth._attempts.clear()  # the per-address limiter is process memory: start each test clean
    await ensure_user(pool, ADMIN, "platform_admin", "platform")
    await ensure_user(pool, LUMEN, "tenant_user", "lumen")
    return lambda: create_app(dsn)


@pytest.fixture
def anon(app):
    with TestClient(app()) as c:
        yield c


@pytest.fixture
def admin(app):
    with TestClient(app()) as c:
        login_as(c, ADMIN)
        yield c


@pytest.fixture
def lumen(app):
    with TestClient(app()) as c:
        login_as(c, LUMEN)
        yield c


def a_call_id(admin) -> str:
    return admin.get("/admin/api/platform/calls?range=all&limit=1").json()["items"][0]["id"]


def bad_login(client, email=ADMIN, password="not the password"):
    return client.post("/admin/api/auth/login", json={"email": email, "password": password},
                       headers={"X-Console": "1"})  # fmt: skip


async def user_id(pool, email) -> str:
    async with access.auth_tx(pool) as conn:
        return str(await conn.fetchval("SELECT user_id FROM console_users WHERE email = $1", email))


# --- danger 1: a tenant user cannot reach another tenant ---


@pytest.mark.parametrize("tenant", OTHER_TENANTS)
@pytest.mark.parametrize("page", TENANT_PAGES)
def test_tenant_user_gets_404_for_any_other_tenant(lumen, tenant, page):
    assert lumen.get(f"/admin/api/tenant/{tenant}/{page}").status_code == 404


@pytest.mark.parametrize("page", ["overview", "calls", "reservations"])
def test_tenant_user_opens_their_own_tenant(lumen, page):
    assert lumen.get(f"/admin/api/tenant/lumen/{page}?range=all").status_code == 200


def test_tenant_user_workspace_is_only_their_tenant(lumen):
    w = lumen.get("/admin/api/workspace").json()
    assert [s["tenant_id"] for s in w["suppliers"]] == ["lumen"]
    assert w["me"] == {"role": "tenant_user", "email": LUMEN, "tenant_id": "lumen"}
    for platform_detail in ("numbers", "greeting", "stt", "llm", "agent", "max_concurrent_calls"):
        assert platform_detail not in w


# --- danger 2: a tenant user cannot reach platform pages ---


@pytest.mark.parametrize("page", PLATFORM_PAGES)
def test_tenant_user_gets_403_for_platform_pages(lumen, page):
    assert lumen.get(f"/admin/api/platform/{page}").status_code == 403


def test_tenant_user_gets_403_for_a_platform_call_customer_and_status(admin, lumen):
    call_id = a_call_id(admin)
    customer = admin.get(f"/admin/api/platform/calls/{call_id}").json()["call"]["customer_id"]
    assert lumen.get(f"/admin/api/platform/calls/{call_id}").status_code == 403
    assert lumen.get(f"/admin/api/platform/customers/{customer or call_id}").status_code == 403
    assert lumen.get("/admin/api/status").status_code == 403


async def test_reads_are_audited_with_the_actor_only_for_the_platform(admin, lumen, pool):
    async def reads():
        async with tenant_tx(pool, "lumen") as conn:
            return [dict(r) for r in await conn.fetch("SELECT actor FROM platform_reads")]

    before = len(await reads())
    lumen.get("/admin/api/tenant/lumen/calls?range=all")
    assert len(await reads()) == before  # reading your own data is not a platform read
    admin.get("/admin/api/tenant/lumen/calls?range=all")
    after = await reads()
    assert len(after) == before + 1 and str(after[-1]["actor"]) == await user_id(pool, ADMIN)


# --- danger 3: sessions ---


def test_no_cookie_or_a_forged_one_is_401(anon):
    assert anon.get("/admin/api/workspace").status_code == 401
    anon.cookies.set(auth.COOKIE, "forged-token", path="/admin")
    assert anon.get("/admin/api/workspace").status_code == 401
    assert anon.get("/admin/api/auth/me").status_code == 401


def test_me_says_who_is_signed_in(lumen):
    assert lumen.get("/admin/api/auth/me").json() == {"email": LUMEN, "name": "", "role": "tenant_user",
                                                       "tenant_id": "lumen"}  # fmt: skip


def test_logout_revokes_the_cookie_server_side(app):
    with TestClient(app()) as c:
        login_as(c, ADMIN)
        token = c.cookies.get(auth.COOKIE)
        assert c.post("/admin/api/auth/logout", headers={"X-Console": "1"}).status_code == 200
    with TestClient(app()) as replay:  # the old cookie, sent again by someone who kept it
        replay.cookies.set(auth.COOKIE, token, path="/admin")
        assert replay.get("/admin/api/workspace").status_code == 401


@pytest.mark.parametrize("ended_by", ["expired", "idle", "disabled", "password_changed"])
async def test_a_session_that_ended_is_401(admin, pool, ended_by):
    token = admin.cookies.get(auth.COOKIE)
    assert admin.get("/admin/api/workspace").status_code == 200
    async with access.auth_tx(pool) as conn:
        if ended_by == "expired":
            await conn.execute("UPDATE console_sessions SET expires_at = now() WHERE token_hash = $1",
                               access.token_hash(token))  # fmt: skip
        elif ended_by == "idle":
            await conn.execute("UPDATE console_sessions SET last_seen = now() - interval '2 hours 1 second' "
                               "WHERE token_hash = $1", access.token_hash(token))  # fmt: skip
    if ended_by == "disabled":
        await access.set_active(pool, ADMIN, False)
    elif ended_by == "password_changed":
        await access.set_password(pool, ADMIN, PASSWORD + " rotated")
    assert admin.get("/admin/api/workspace").status_code == 401


# --- danger 4: brute force ---


def test_lockout_after_five_failures(anon):
    for _ in range(access.MAX_FAILED_LOGINS):
        assert bad_login(anon).status_code == 401
    locked = bad_login(anon, password=PASSWORD)  # the right password, too late
    assert locked.status_code == 401
    unknown = bad_login(anon, email="nobody@nowhere.test")
    assert unknown.status_code == 401 and unknown.json() == locked.json()  # nothing to tell them apart


def test_twenty_failures_from_one_address_then_429(anon, pool):
    assert (
        anon.post(
            "/admin/api/auth/login", json={"email": LUMEN, "password": PASSWORD}, headers={"X-Console": "1"}
        ).status_code
        == 200
    )  # fmt: skip  (successes do not count)
    for i in range(auth.LOGIN_ATTEMPTS_PER_WINDOW):
        assert bad_login(anon, email=f"spray{i}@nowhere.test").status_code == 401
    assert bad_login(anon, email="spray-last@nowhere.test").status_code == 429


async def test_failed_logins_are_audited(anon, pool):
    bad_login(anon, email=LUMEN)
    async with access.auth_tx(pool) as conn:
        row = await conn.fetchrow("""SELECT a.action, a.detail FROM console_audit a JOIN console_users u USING (user_id)
                                     WHERE u.email = $1 ORDER BY a.at DESC LIMIT 1""", LUMEN)  # fmt: skip
    assert row["action"] == "login_failed" and row["detail"]["reason"] == "password"


# --- danger 5: settings and CSRF ---


def test_sharing_change_needs_the_console_header_and_our_origin(admin, lumen):
    url, body = "/admin/api/platform/sharing/lumen", {"share_excerpts": False}
    assert admin.put(url, json=body).status_code == 403
    assert admin.put(url, json=body, headers={"X-Console": "1", "Origin": "https://evil.example"}).status_code == 403
    assert lumen.put(url, json=body, headers={"X-Console": "1"}).status_code == 403
    assert admin.put(url, json=body, headers={"X-Console": "1", "Origin": "http://testserver"}).status_code == 200
    assert admin.put("/admin/api/platform/sharing/nobody", json=body, headers={"X-Console": "1"}).status_code == 404


def test_login_needs_the_console_header(anon):
    res = anon.post("/admin/api/auth/login", json={"email": ADMIN, "password": PASSWORD})
    assert res.status_code == 403 and auth.COOKIE not in res.cookies


# --- cookie and headers ---


def test_cookie_flags(anon, monkeypatch):
    set_cookie = login_as(anon, ADMIN).headers["set-cookie"]
    assert "HttpOnly" in set_cookie and re.search(r"SameSite=strict", set_cookie, re.I) and "Path=/admin" in set_cookie
    assert "Secure" not in set_cookie  # plain http test server
    monkeypatch.setenv("CONSOLE_SECURE_COOKIES", "1")
    assert "Secure" in login_as(anon, ADMIN).headers["set-cookie"]


def test_security_headers_and_no_api_docs(admin):
    res = admin.get("/admin/api/workspace")
    assert res.headers["x-frame-options"] == "DENY" and res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["referrer-policy"] == "no-referrer" and res.headers["cache-control"] == "no-store"
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert admin.get(path).status_code == 404


# --- danger 7: excerpts ---


async def _hotel_call(pool, *, contact_tool: bool) -> str:
    """A platform call that hops to Lumen (hotel search) and to Roadway (car search), with clean caller turns.

    Steps are a few ms apart: excerpt_for places turns and hops by their offset from call start, and in a real call
    they are seconds apart; without the gap every step of this fast test would share one millisecond."""
    gateway = ToolGateway(pool, MockTravelBackend(pool))  # no reseed: the module's history stays
    call = await gateway.start_conversation("platform", "inbound")
    steps = [
        lambda: call.heard_caller("Find me a hotel in Paris for two nights please."),
        lambda: call.call("search_hotels", json.dumps({"city": "Paris", "check_in": OUT, "nights": 2, "guests": 1})),
        lambda: call.heard_agent("Lumen has a few hotels in Paris, the first is a four star near the river."),
        lambda: call.heard_caller("And a car in Rome as well."),
        lambda: call.call("search_cars", json.dumps({"city": "Rome", "pickup_date": OUT, "return_date": OUT})),
        lambda: call.heard_agent("Roadway has an economy car in Rome."),
        # within the 20 s guard of every turn above
        *([lambda: call.call("save_contact", json.dumps({"email": "someone@example.com"}))] if contact_tool else []),
        lambda: call.heard_caller("My card is 4242 4242 4242 4242 and mail me at a.b@example.com"),
    ]
    for step in steps:
        result = step()
        if asyncio.iscoroutine(result):
            await result
        await asyncio.sleep(0.005)
    await call.close()
    return str(call.conversation_id)


def _lumen_row(client, call_id):
    data = client.get("/admin/api/tenant/lumen/calls?range=all&limit=100").json()
    return data, next(c for c in data["items"] if c["id"] == call_id)


async def test_excerpts_follow_the_switch(admin, lumen, pool):
    put = lambda on: admin.put("/admin/api/platform/sharing/lumen", json={"share_excerpts": on},  # noqa: E731
                               headers={"X-Console": "1"}).json()  # fmt: skip
    put(False)
    admin.put("/admin/api/platform/sharing/roadway", json={"share_excerpts": False}, headers={"X-Console": "1"})
    off_call = await _hotel_call(pool, contact_tool=False)
    data, row = _lumen_row(lumen, off_call)
    assert data["excerpts"] is False and "excerpt" not in row

    assert put(True)["share_excerpts"] is True
    assert {"tenant_id": "lumen", "share_excerpts": True}.items() <= next(
        x for x in admin.get("/admin/api/platform/sharing").json()["items"] if x["tenant_id"] == "lumen"
    ).items()
    _, old = _lumen_row(lumen, off_call)
    assert old["excerpt"] is None  # switching on applies to new calls only

    on_call = await _hotel_call(pool, contact_tool=False)
    _, row = _lumen_row(lumen, on_call)
    text = " ".join(t["text"] for t in row["excerpt"])
    assert "hotel in Paris" in text and "four star" in text
    assert "Rome" not in text and "Roadway" not in text  # only around Lumen's own hop
    assert "@" not in text and not re.search(r"\d{8}", text) and "4242" not in text
    assert len(row["excerpt"]) <= 12 and all(len(t["text"]) <= 300 for t in row["excerpt"])

    near_contact = await _hotel_call(pool, contact_tool=True)
    _, row = _lumen_row(lumen, near_contact)
    assert row["excerpt"] is None  # every turn sat near a contact tool

    async with tenant_tx(pool, "roadway") as conn:  # Roadway, switch off, got nothing from the same calls
        assert await conn.fetchval("SELECT count(*) FROM partner_calls WHERE excerpt IS NOT NULL") == 0

    off = put(False)
    assert off["purged"] >= 1
    data, row = _lumen_row(lumen, on_call)
    assert data["excerpts"] is False and "excerpt" not in row
    async with tenant_tx(pool, "lumen") as conn:
        assert await conn.fetchval("SELECT count(*) FROM partner_calls WHERE excerpt IS NOT NULL") == 0


async def test_sharing_changes_are_audited(admin, pool):
    admin.put("/admin/api/platform/sharing/roadway", json={"share_excerpts": False}, headers={"X-Console": "1"})
    async with access.auth_tx(pool) as conn:
        row = await conn.fetchrow("SELECT user_id, detail FROM console_audit WHERE action = 'sharing_changed' "
                                  "ORDER BY at DESC LIMIT 1")  # fmt: skip
    assert str(row["user_id"]) == await user_id(pool, ADMIN) and row["detail"]["tenant_id"] == "roadway"
