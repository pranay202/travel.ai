"""Sixty days of demo history on the platform and, since spec 2026-12-26 §6, on each supplier too.

Platform rows (calls, demo trips, supplier_calls) and supplier rows (SK900-SK999 flights, DEMO- reservations,
demo partner_calls) are all findable by their markers and removed by clear() without touching the seed.
"""

import json
import re

from travel_core import demo_history
from travel_core.db import tenant_tx
from travel_core.travel.mock import SEED

SUPPLIERS = ("skyline", "lumen", "roadway")


async def fetchval(pool, tenant, sql, *args):
    async with tenant_tx(pool, tenant) as conn:
        return await conn.fetchval(sql, *args)


async def test_demo_history_is_removable_and_spares_the_seed(pool, backend):
    stats = await demo_history.generate(pool, seed=7)
    assert stats["calls"] > 500 and stats["turns"] > stats["calls"]
    again = await demo_history.generate(pool, seed=7)  # clears the first run before writing
    assert again["calls"] == stats["calls"]
    async with tenant_tx(pool, "platform") as conn:
        demo = await conn.fetchval("SELECT count(*) FROM conversations WHERE source = 'demo'")
        await demo_history.clear(conn)
        left = await conn.fetchval("SELECT count(*) FROM conversations WHERE source = 'demo'")
        trips = await conn.fetchval("SELECT array_agg(reference ORDER BY reference) FROM travel_trips")
    assert demo == stats["calls"] and left == 0
    platform = next(t for t in json.loads(SEED.read_text())["tenants"] if t["tenant_id"] == "platform")
    assert trips == sorted(t["reference"] for t in platform["trips"])  # every seed.json trip survives


async def test_demo_history_includes_trip_calls_with_cars(pool, backend):
    await demo_history.generate(pool, seed=11)
    async with tenant_tx(pool, "platform") as conn:
        made = await conn.fetch(
            """SELECT c.booking_reference, t.reference IS NOT NULL AS exists, t.service_fee
               FROM conversations c LEFT JOIN travel_trips t ON t.reference = c.booking_reference
               WHERE c.source = 'demo' AND c.outcome = 'booked'"""
        )
        kinds = await conn.fetchval(
            "SELECT array_agg(DISTINCT kind ORDER BY kind) FROM travel_trip_items "
            "WHERE supplier_confirmation LIKE 'DEMO-%'"
        )
        changed = await conn.fetchval("SELECT count(*) FROM travel_trip_items WHERE status = 'changed'")
        hops = await conn.fetchval(
            """SELECT count(*) FROM supplier_calls WHERE conversation_id IN
                   (SELECT conversation_id FROM conversations WHERE source = 'demo')"""
        )
    assert made and all(r["exists"] for r in made) and {r["service_fee"] for r in made} == {99900}
    assert all(re.fullmatch(demo_history.DEMO_TRIP_PATTERN, r["booking_reference"]) for r in made)
    assert kinds == ["car", "flight", "hotel"] and changed > 0 and hops > 0


async def test_each_supplier_holds_its_side_of_the_demo_trips(pool, backend):
    await demo_history.generate(pool, seed=11)
    # The platform's demo trip items point at real supplier rows, sold by the platform.
    async with tenant_tx(pool, "platform") as conn:
        items = {r["supplier_confirmation"]: r["supplier_tenant_id"] for r in await conn.fetch(
            "SELECT supplier_confirmation, supplier_tenant_id FROM travel_trip_items "
            "WHERE supplier_confirmation LIKE 'DEMO-%'")}  # fmt: skip
    tables = {"skyline": ("travel_bookings", "reference"), "lumen": ("travel_hotel_stays", "confirmation"),
              "roadway": ("travel_car_rentals", "confirmation")}  # fmt: skip
    for tenant, (table, col) in tables.items():
        async with tenant_tx(pool, tenant) as conn:
            rows = await conn.fetch(f"SELECT {col} AS c, seller_tenant_id FROM {table} WHERE {col} LIKE 'DEMO-%'")
        assert rows and {r["seller_tenant_id"] for r in rows} == {"platform"}
        assert {r["c"] for r in rows} == {c for c, t in items.items() if t == tenant}
    # Demo flights are SK900-SK999 and never sellable: zero seats, so a live search can't offer them.
    assert await fetchval(pool, "skyline", "SELECT count(*) FROM travel_flights WHERE flight_number ~ '^SK9' "
                                           "AND seats_left > 0") == 0  # fmt: skip


async def test_demo_partner_calls_bill_only_written_suppliers(pool, backend):
    await demo_history.generate(pool, seed=11)
    for tenant in SUPPLIERS:
        async with tenant_tx(pool, tenant) as conn:
            billed = await conn.fetchval(
                "SELECT count(*) FROM partner_calls WHERE source = 'demo' AND billable AND minute_charge > 0"
            )
            wrong = await conn.fetchval(
                "SELECT count(*) FROM partner_calls WHERE source = 'demo' AND NOT billable AND minute_charge <> 0"
            )
            mentioned = await conn.fetchval("SELECT count(*) FROM partner_calls WHERE source = 'demo'")
        assert billed > 0 and wrong == 0 and mentioned > billed, tenant


async def test_clear_removes_supplier_demo_rows_only(pool, backend):
    async def supplier_counts():
        out = {}
        for tenant in SUPPLIERS:
            async with tenant_tx(pool, tenant) as conn:
                out[tenant] = [await conn.fetchval(f"SELECT count(*) FROM {t}") for t in
                               ("travel_flights", "travel_bookings", "travel_hotel_stays", "travel_car_rentals",
                                "partner_calls", "travel_writes", "travel_item_writes")]  # fmt: skip
        return out

    before = await supplier_counts()
    await demo_history.generate(pool, seed=5)
    assert await supplier_counts() != before
    for tenant in SUPPLIERS:
        async with tenant_tx(pool, tenant) as conn:
            await demo_history.clear(conn)
    assert await supplier_counts() == before


async def test_reseeding_removes_demo_history_everywhere(pool, backend):
    await demo_history.generate(pool, seed=5)
    await backend.seed()
    assert await fetchval(pool, "platform", "SELECT count(*) FROM conversations WHERE source = 'demo'") == 0
    for tenant in SUPPLIERS:
        assert await fetchval(pool, tenant, "SELECT count(*) FROM partner_calls WHERE source = 'demo'") == 0
