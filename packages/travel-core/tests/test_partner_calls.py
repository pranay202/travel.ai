"""Partner call rows: what a supplier sees of a platform call (spec 2026-12-26 §1, owner decisions 5, 8, 9).

When a platform call ends, Conversation.close() writes one partner_calls row in each supplier's own tenant for every
supplier Dora touched: what she did there, its confirmations, the traveller names, and its share of the per-minute
charge when a write went through. Never the caller's phone, email or the transcript.
"""

import json
from datetime import UTC, datetime, timedelta

from travel_core.db import tenant_tx

OUT = (datetime.now(UTC).date() + timedelta(days=14)).isoformat()


async def use(call, tool, **args):
    return await call.call(tool, json.dumps(args, default=str))


async def partner_rows(pool, tenant, conversation_id):
    async with tenant_tx(pool, tenant) as conn:
        return [dict(r) for r in await conn.fetch("SELECT * FROM partner_calls WHERE conversation_id = $1",
                                                  conversation_id)]  # fmt: skip


async def test_booked_call_leaves_a_billable_row_at_each_written_supplier(call, pool):
    found = await use(call, "search_flights", origin="New York", destination="Paris", departure_date=OUT, passengers=1)
    hotels = await use(call, "search_hotels", city="Paris", check_in=OUT, nights=2, guests=1)
    held = await use(call, "prepare_trip", flights=[{"flight_id": found["flights"][0]["flight_id"],
                                                     "fare_class": "Basic"}],
                     hotels=[{"offer_id": hotels["hotels"][0]["offer_id"], "rate_plan": "Flexible"}], cars=[],
                     travellers=[{"first_name": "Asha", "last_name": "Rao"}], email="asha@example.com")  # fmt: skip
    call.heard_agent("Shall I book it?")
    call.heard_caller("Yes please.")
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert done["done"], done
    await call.close()
    async with tenant_tx(pool, "platform") as conn:
        by_kind = {r["kind"]: r["supplier_confirmation"] for r in await conn.fetch(
            "SELECT kind, supplier_confirmation FROM travel_trip_items WHERE reference = $1",
            done["trip"]["reference"])}  # fmt: skip

    (sky,) = await partner_rows(pool, "skyline", call.conversation_id)
    (lumen,) = await partner_rows(pool, "lumen", call.conversation_id)
    assert set(sky["actions"]) >= {"search", "quote", "book"} and sky["billable"] and lumen["billable"]
    assert sky["confirmations"] == [by_kind["flight"]]
    assert lumen["confirmations"] == [by_kind["hotel"]]
    assert sky["travellers"] == ["Asha Rao"] and sky["outcome"] == "booked" and sky["seller_tenant_id"] == "platform"
    # Two suppliers written to: each carries half of the call's minute charge (a near-zero test call rounds to 0).
    assert sky["minute_charge"] == lumen["minute_charge"] >= 0
    assert "asha@example.com" not in json.dumps({k: str(v) for k, v in sky.items()})
    assert await partner_rows(pool, "roadway", call.conversation_id) == []  # not touched
    assert await partner_rows(pool, "platform", call.conversation_id) == []  # the platform's own rows are elsewhere


async def test_search_only_call_mentions_the_supplier_but_is_not_billed(call, pool):
    await use(call, "search_cars", city="Rome", pickup_date=OUT, return_date=OUT)
    await call.close()
    (row,) = await partner_rows(pool, "roadway", call.conversation_id)
    assert (row["actions"], row["billable"], row["confirmations"], row["minute_charge"]) == (["search"], False, [], 0)


async def test_a_call_that_touches_no_supplier_writes_nothing(call, pool):
    await use(call, "lookup_policy", question="what is your service fee")  # the platform's own policy only
    await call.close()
    for tenant in ("skyline", "lumen", "roadway"):
        assert await partner_rows(pool, tenant, call.conversation_id) == []


async def test_verified_trip_change_names_the_supplier_confirmation(call, pool):
    found = await use(call, "find_booking", reference="HSV3C9", first_name="Kabir", last_name="Malhotra")
    assert found["verified"]
    await use(call, "prepare_cancellation", item=1)
    await call.close()
    (row,) = await partner_rows(pool, "roadway", call.conversation_id)
    assert row["confirmations"] == ["RHSV3C9A"] and row["travellers"] == ["Kabir Malhotra"]
    assert "quote" in row["actions"] and not row["billable"]
