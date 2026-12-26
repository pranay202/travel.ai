"""Dora is the platform's one agent; suppliers supply services and have no agent (spec 2026-12-26, owner decisions 3-4).

Covers the platform account in the seed, the gateway refusing a call to a tenant with no agent, Dora's greeting, the
seed holding no stale direct-sale data, and Dora reaching a supplier's own policies through the hop.
"""

import json

import pytest

from travel_core.db import resolve_tenant, tenant_tx
from travel_core.tools.gateway import NoAgent
from travel_core.voice.settings import build_settings


async def test_platform_account_owns_the_number_and_is_the_only_agent(backend, pool):
    assert await resolve_tenant(pool, "+15708322674") == "platform"
    rows = {}
    for tid in ("platform", "skyline", "lumen", "roadway"):
        async with tenant_tx(pool, tid) as conn:
            rows[tid] = await conn.fetchrow("SELECT kind, name, agent_name, voice FROM tenants")
    assert dict(rows["platform"]) == {"kind": "platform", "name": "travel.voice.ai", "agent_name": "Dora",
                                      "voice": "aura-2-thalia-en"}  # fmt: skip
    for tid in ("skyline", "lumen", "roadway"):
        assert rows[tid]["kind"] == "supplier" and rows[tid]["agent_name"] is None


async def test_a_call_to_a_supplier_is_refused(gateway):
    with pytest.raises(NoAgent):
        await gateway.start_conversation("skyline", "inbound")


async def test_dora_greets_without_a_company_name(call):
    settings = build_settings(call.tenant, "inbound")
    assert settings["agent"]["greeting"] == "Hi, I'm Dora, your travel assistant. How can I help with your trip?"
    assert "Dora" in settings["agent"]["think"][0]["prompt"]


async def test_seed_has_no_direct_supplier_sales(backend, pool):
    """Every seeded reservation at a supplier was sold by the platform: no call reaches a supplier directly."""
    for tid, table in (("skyline", "travel_bookings"), ("lumen", "travel_hotel_stays"),
                       ("roadway", "travel_car_rentals")):  # fmt: skip
        async with tenant_tx(pool, tid) as conn:
            sellers = {r["s"] for r in await conn.fetch(f"SELECT DISTINCT seller_tenant_id AS s FROM {table}")}
        assert sellers <= {"platform"}, (tid, sellers)


async def test_former_direct_bookings_are_platform_trips(backend, pool):
    async with tenant_tx(pool, "platform") as conn:
        n = await conn.fetchval("SELECT count(*) FROM travel_trips WHERE reference = ANY($1)",
                                ["BRV4K2", "QTX7M9", "NVR6P3", "KJW8T5", "ZHT5N8"])  # fmt: skip
    assert n == 5


async def test_dora_answers_a_supplier_policy_through_the_hop(call, pool):
    result = await call.call("lookup_policy", json.dumps({"question": "how much checked baggage"}))
    assert any("baggage" in p["topic"].lower() for p in result["policies"]), result
    await call.close()
    async with tenant_tx(pool, "platform") as conn:
        hops = await conn.fetch("SELECT supplier_tenant_id, action FROM supplier_calls WHERE conversation_id = $1",
                                call.conversation_id)  # fmt: skip
    assert ("skyline", "policy") in {(h["supplier_tenant_id"], h["action"]) for h in hops}


async def test_dora_knows_todays_date(call):
    """Found on the first scripted voice call (2026-12-26): without the date the model read "January 10th" as a past
    date and refused to search. The prompt carries today's date in the platform's time zone."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    today = datetime.now(ZoneInfo("Asia/Kolkata"))
    prompt = build_settings(call.tenant, "inbound")["agent"]["think"][0]["prompt"]
    assert f"Today is {today:%A} {today.day} {today:%B %Y}" in prompt


async def test_hotel_policy_is_not_crowded_out_by_flight_policies(call):
    """Found on the scripted voice call (2026-12-26): "what time can we check in at the hotel" matched the platform's
    and the airline's check-in texts first, and a cap of three dropped Lumen's answer."""
    result = await call.call("lookup_policy", json.dumps({"question": "what time can we check in at the hotel"}))
    assert "Check-in and check-out times" in [p["topic"] for p in result["policies"]], result


async def test_dora_starts_hotel_and_car_on_the_landing_day(call):
    """Found on the scripted voice call (2026-12-26): Dora put the hotel and car on the departure day of an overnight
    flight. The rules tell her to use the arrival day unless the caller says otherwise."""
    prompt = build_settings(call.tenant, "inbound")["agent"]["think"][0]["prompt"]
    assert "the day the flight lands" in prompt
