"""Admin console API (spec 2026-12-26 §3-4): a Platform workspace across every tenant and a Tenant workspace per
supplier, every list with a from/to date range and pagination. Runs on the shared test database with the seed and
demo history (platform and suppliers) written once for the module."""

import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from travel_console import admin_api
from travel_console.server import create_app
from travel_core import billing, demo_history
from travel_core.db import tenant_tx
from travel_core.testing import PASSWORD, ensure_user, login_as

TODAY = date.today()
FROM = (TODAY - timedelta(days=29)).isoformat()
RANGE = f"from={FROM}&to={TODAY.isoformat()}"
SUPPLIERS = ("skyline", "lumen", "roadway")

PLATFORM_LISTS = ["calls", "bookings", "customers", "actions", "tenants"]
TENANT_LISTS = ["calls", "reservations"]


@pytest.fixture(scope="module")
async def history(dsn, pool):
    """Seed once for the module: demo history is the slow part."""
    from travel_core.travel.mock import MockTravelBackend

    await MockTravelBackend(pool).seed()
    return await demo_history.generate(pool, seed=3)


@pytest.fixture
async def client(dsn, history, monkeypatch, pool):
    """Signed in as a platform admin (console RBAC): every page of both workspaces is open to it."""
    monkeypatch.setattr(admin_api, "GATEWAY_URL", "http://127.0.0.1:9")  # nothing listens: gateway shows offline
    email = await ensure_user(pool, "admin@platform.test", "platform_admin", "platform")
    with TestClient(create_app(dsn)) as c:
        login_as(c, email)
        yield c


def get(client, path):
    r = client.get(f"/admin/api{path}")
    assert r.status_code == 200, (path, r.status_code, r.text[:300])
    return r.json()


# --- shape and access ---


@pytest.mark.parametrize("page", ["overview", "dora", "system", *PLATFORM_LISTS])
def test_platform_pages_answer(client, page):
    get(client, f"/platform/{page}?{RANGE}")


@pytest.mark.parametrize("tenant", SUPPLIERS)
@pytest.mark.parametrize("page", ["overview", *TENANT_LISTS])
def test_tenant_pages_answer(client, tenant, page):
    get(client, f"/tenant/{tenant}/{page}?{RANGE}")


def test_a_url_can_only_name_one_of_the_platforms_suppliers(client):
    for tid in ("nobody", "platform"):
        assert client.get(f"/admin/api/tenant/{tid}/overview").status_code == 404


def test_workspace_is_the_platform_and_its_suppliers(client):
    w = get(client, "/workspace")
    assert (w["tenant_id"], w["name"], w["agent"], w["currency"]) == ("platform", "travel.voice.ai", "Dora", "INR")
    assert w["numbers"] == ["+15708322674"] and w["greeting"].startswith("Hi, I'm Dora")
    assert [(s["tenant_id"], s["name"], s["kinds"]) for s in w["suppliers"]] == [
        ("lumen", "Lumen Hotels", ["hotel"]), ("roadway", "Roadway Rentals", ["car"]),
        ("skyline", "Skyline Airways", ["flight"])]  # fmt: skip


@pytest.mark.parametrize("path", [*(f"/platform/{p}" for p in PLATFORM_LISTS), "/tenant/lumen/calls",
                                  "/tenant/skyline/reservations", "/tenant/skyline/flights"])  # fmt: skip
def test_every_list_pages_with_a_total(client, path):
    first = get(client, f"{path}?{RANGE}&limit=25&offset=0")
    assert {"total", "items"} <= first.keys() and len(first["items"]) <= 25
    if first["total"] > 25:
        second = get(client, f"{path}?{RANGE}&limit=25&offset=25")
        assert second["total"] == first["total"] and second["items"] != first["items"]
    assert client.get(f"/admin/api{path}?limit=500").status_code == 422  # page sizes are 25, 50 or 100 at most


def test_date_range_narrows_lists(client):
    day = (TODAY - timedelta(days=3)).isoformat()
    one = get(client, f"/platform/calls?from={day}&to={day}&limit=100")
    wide = get(client, f"/platform/calls?{RANGE}&limit=25")
    assert 0 < one["total"] < wide["total"]
    assert all(c["started_at"][:10] in (day, (TODAY - timedelta(days=4)).isoformat()) for c in one["items"])  # IST
    assert client.get("/admin/api/platform/calls?from=not-a-date").status_code == 422


# --- platform money (BUSINESS.md platform money rules) ---


def test_platform_pnl_follows_the_rules(client):
    d = get(client, f"/platform/overview?{RANGE}")
    assert len(d["series"]) == 30 and len(d["tenant_avg"]) == 30
    for x in d["series"]:
        plan = len(SUPPLIERS) * billing.plan_fee_for_day(date.fromisoformat(x["day"])) / 100
        assert x["plan_fees"] == pytest.approx(plan, abs=0.01)
        assert x["income"] == pytest.approx(x["plan_fees"] + x["minute_charges"] + x["service_fees"], abs=0.01)
        assert x["profit"] == pytest.approx(x["income"] - x["cost"], abs=0.01)
    t = d["tiles"]
    assert t["income"] == pytest.approx(sum(x["income"] for x in d["series"]), abs=0.05)
    assert t["calls"] > 0 and t["bookings"] > 0 and t["minute_charges"] > 0 and t["service_fees"] > 0
    assert {"income", "cost", "profit", "calls"} <= d["prev"].keys()


def test_average_tenant_pnl_is_the_mean_of_the_tenants(client):
    avg = get(client, f"/platform/overview?{RANGE}")["tenant_avg"]
    each = [get(client, f"/tenant/{t}/overview?{RANGE}")["series"] for t in SUPPLIERS]
    for i in (0, 15, 29):
        for k in ("income", "cost", "profit"):
            assert avg[i][k] == pytest.approx(sum(s[i][k] for s in each) / len(SUPPLIERS), abs=0.01)


def test_minute_charges_match_between_platform_and_tenants(client):
    platform = get(client, f"/platform/overview?{RANGE}")["tiles"]["minute_charges"]
    tenants = sum(get(client, f"/tenant/{t}/overview?{RANGE}")["tiles"]["minute_charges"] for t in SUPPLIERS)
    assert platform == pytest.approx(tenants, rel=0.01)  # same calls, same rule; paise rounding only


def test_tenants_page_one_row_per_supplier(client):
    rows = get(client, f"/platform/tenants?{RANGE}")["items"]
    assert sorted(r["tenant_id"] for r in rows) == sorted(SUPPLIERS)
    for r in rows:
        assert r["profit"] == pytest.approx(r["income"] - r["plan_fee"] - r["minute_charges"], abs=0.01)
        assert r["calls_mentioning"] >= r["calls_booking"] > 0


# --- platform calls ---


def test_calls_show_services_mentioned_and_booked(client):
    data = get(client, f"/platform/calls?{RANGE}&limit=100")
    # A demo call: other suites leave near-zero-length live calls in the shared database.
    c = next(c for c in data["items"] if c["outcome"] == "booked" and c["source"] == "demo")
    assert any(s["booked"] for s in c["services"]) and c["duration_s"] > 0
    assert {"customer_name", "customer_email", "caller_masked", "voice_cost", "minute_charge", "sale_value"} <= c.keys()
    booked_at_lumen = get(client, f"/platform/calls?{RANGE}&tenant=lumen&tenant_mode=booked&limit=100")["items"]
    assert booked_at_lumen and all(any(s["tenant"] == "lumen" and s["booked"] for s in x["services"])
                                   for x in booked_at_lumen)  # fmt: skip


def test_call_detail_has_tenant_and_customer_panels(client):
    booked = next(c for c in get(client, f"/platform/calls?{RANGE}&outcome=booked&limit=100")["items"]
                  if c["source"] == "demo")  # fmt: skip
    d = get(client, f"/platform/calls/{booked['id']}")
    assert d["trip"]["reference"] == booked["booking_ref"] and d["turns"] and d["tools"]
    panel = {p["tenant"]: p for p in d["tenants"]}
    assert "skyline" in panel and "book" in panel["skyline"]["actions"]
    assert panel["skyline"]["confirmations"] and panel["skyline"]["billed_share"] > 0
    assert d["customer"]["email"].endswith("@demo.example") and d["customer"]["calls"] >= 1
    assert client.get("/admin/api/platform/calls/does-not-exist").status_code == 404


def test_dora_page_has_by_tenant_table(client):
    d = get(client, f"/platform/dora?{RANGE}")
    assert d["workspace"]["agent"] == "Dora" and d["tools"]
    rows = {r["tenant"]: r for r in d["by_tenant"]}
    assert set(rows) == set(SUPPLIERS) and all(0 <= r["conversion"] <= 1 for r in rows.values())


def test_bookings_label_each_item_with_its_tenant(client):
    items = get(client, f"/platform/bookings?{RANGE}&limit=50")["items"]
    assert items and all(i["supplier"] in SUPPLIERS and i["confirmation"] for b in items for i in b["items"])


# --- tenant workspace (BUSINESS rule 9: never the caller's phone, email or transcript) ---


def test_tenant_calls_are_its_partner_rows_only(client):
    data = get(client, f"/tenant/lumen/calls?{RANGE}&limit=100")
    assert data["total"] > 0
    text = json.dumps(data)
    assert "@" not in text and "+91" not in text and "turns" not in text and "caller_masked" not in text
    for c in data["items"]:
        assert {"started_at", "duration_s", "outcome", "description", "confirmations", "travellers"} <= c.keys()
        assert all(conf.startswith(("DEMO-", "L")) for conf in c["confirmations"])


def test_tenant_overview_costs_are_plan_plus_minutes(client):
    d = get(client, f"/tenant/roadway/overview?{RANGE}")
    for x in d["series"]:
        plan = billing.plan_fee_for_day(date.fromisoformat(x["day"])) / 100
        assert x["cost"] == pytest.approx(plan + x["minute_charges"], abs=0.01)
    assert d["tiles"]["reservations"] > 0 and d["tiles"]["calls_booking"] > 0


def test_tenant_reservations_and_flights(client):
    stays = get(client, f"/tenant/lumen/reservations?{RANGE}&limit=100")["items"]
    assert stays and {r["kind"] for r in stays} == {"hotel"} and {r["sold_by"] for r in stays} == {"platform"}
    flights = get(client, f"/tenant/skyline/flights?{RANGE}&limit=25")
    assert (
        flights["total"] > 0 and {"flight_number", "departs_at", "seats_left", "booked"} <= flights["items"][0].keys()
    )
    assert client.get("/admin/api/tenant/lumen/flights").status_code == 404  # flights are an airline page only


async def test_platform_reads_of_a_supplier_are_audited(client, pool):
    async def reads():
        async with tenant_tx(pool, "roadway") as conn:
            return await conn.fetchval("SELECT count(*) FROM platform_reads")

    before = await reads()
    get(client, f"/platform/tenants?{RANGE}")
    get(client, f"/tenant/roadway/calls?{RANGE}")
    assert await reads() >= before + 2


# --- system and access ---


def test_system_lists_every_tenant(client):
    s = get(client, "/platform/system")
    assert s["gateway"]["ok"] is False and "commit_booking" in s["tools"]
    assert sorted(t["tenant_id"] for t in s["tenants"]) == ["lumen", "platform", "roadway", "skyline"]
    assert s["database"]["migrations"][-1] == "006_traveller_accounts.sql"


def test_signed_out_gets_nothing_but_the_page_and_assets(client):
    client.post("/admin/api/auth/logout", headers={"X-Console": "1"})
    assert client.get("/admin/api/platform/system").status_code == 401
    assert client.get("/admin/").status_code == 200  # the login form: no data in it
    assert client.get("/admin/static/app.css").status_code == 200  # assets hold no data
    assert PASSWORD  # the shared test password exists (travel_core.testing)


def test_all_time_has_no_date_filter(client):
    """No from/to = "All time": lists cover everything, charts start at the first day with calls (demo: 60 days)."""
    wide = get(client, f"/platform/calls?{RANGE}")["total"]
    every = get(client, "/platform/calls")["total"]
    assert every > wide
    d = get(client, "/platform/overview")
    assert len(d["series"]) >= 60 and d["prev"] == {}  # no previous period to compare with
    assert len(get(client, "/tenant/skyline/overview")["series"]) >= 60


# --- travellers with a web account, and what was emailed to them ---


@pytest.fixture
async def web_booking(client, pool):
    """A traveller who signed up on the web page and booked there, removed afterwards (the history is shared)."""
    from travel_core import travellers
    from travel_core.db import tenant_tx
    from travel_core.tools.gateway import ToolGateway
    from travel_core.travel.mock import MockTravelBackend

    challenge, code = await travellers.request_code(pool, "platform", "webb@example.com")
    token = await travellers.verify_code(pool, "platform", challenge, code)
    account = await travellers.session_account(pool, "platform", token)
    await travellers.set_name(pool, "platform", account, "Wanda", "Webb")
    account = await travellers.session_account(pool, "platform", token)
    call = await ToolGateway(pool, MockTravelBackend(pool)).start_conversation(
        "platform", "browser", caller_masked="Browser caller", customer_ids=account.customer_ids
    )
    found = await call.call("search_flights", json.dumps({"origin": "New York", "destination": "Paris"}))
    held = await call.call("prepare_trip", json.dumps({
        "flights": [{"flight_id": found["flights"][0]["flight_id"]}],
        "travellers": [{"first_name": "Wanda", "last_name": "Webb"}]}))  # fmt: skip
    call.heard_agent("Shall I book it?")
    call.heard_caller("Yes.")
    done = await call.call("commit_booking", json.dumps({"confirmation_id": held["confirmation_id"]}))
    await call.close()
    reference = done["trip"]["reference"]
    yield {"reference": reference, "customer_id": account.customer_ids[0], "call_id": str(call.conversation_id)}
    async with tenant_tx(pool, "platform") as conn:
        for table in ("traveller_messages", "traveller_contacts", "travel_trips"):
            await conn.execute(f"DELETE FROM {table} WHERE customer_id = $1::uuid", account.customer_ids[0])
        await conn.execute("DELETE FROM pending_confirmations WHERE conversation_id = $1", call.conversation_id)
        await conn.execute("DELETE FROM travel_customers WHERE customer_id = $1::uuid", account.customer_ids[0])
    async with travellers._auth_tx(pool, "platform") as conn:
        await conn.execute("DELETE FROM traveller_accounts")


def test_a_web_booking_shows_its_channel_and_email(client, web_booking):
    ref = web_booking["reference"]
    (b,) = get(client, f"/platform/bookings?channel=web&q={ref}")["items"]
    assert (b["channel"], b["call_id"], b["email_status"]) == ("browser", web_booking["call_id"], "queued")
    assert b["customer_name"] == "Wanda Webb"
    assert get(client, f"/platform/bookings?channel=phone&q={ref}")["total"] == 0
    everywhere = get(client, f"/platform/bookings?{RANGE}")["total"]
    assert everywhere == sum(get(client, f"/platform/bookings?{RANGE}&channel={c}")["total"]
                             for c in ("web", "phone", "none"))  # fmt: skip
    (c,) = get(client, f"/platform/calls?direction=browser&q={ref}")["items"]
    assert c["customer_name"] == "Wanda Webb" and c["outcome"] == "booked"


def test_accounts_and_messages_are_shown_without_their_text(client, web_booking):
    (c,) = get(client, "/platform/customers?account=yes")["items"]
    assert c["id"] == web_booking["customer_id"] and c["signed_up_at"] and c["last_login_at"]
    none = get(client, "/platform/customers?account=no")["total"]
    assert none and none + 1 == get(client, "/platform/customers")["total"]
    for path in (f"/platform/customers/{c['id']}", f"/platform/calls/{web_booking['call_id']}"):
        d = get(client, path)
        (m,) = d["messages"]
        assert (m["kind"], m["status"], m["address"]) == ("booking_confirmation", "queued", "webb@example.com")
        assert "body" not in m and "subject" not in m
        assert d["customer"]["account"]["email"] == "webb@example.com"
