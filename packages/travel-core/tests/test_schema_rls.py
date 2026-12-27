"""Migration 003 (multi-tenant trips): every new tenant-owned table is under the same forced row-level security as
the rest of the schema (CONSTRAINTS #2), so one tenant's transaction never sees another tenant's rows."""

from travel_core.db import tenant_tx

NEW_TABLES = ["travel_suppliers", "partner_grants", "supplier_calls", "travel_rate_plans", "travel_hotels",
              "travel_cars", "travel_hotel_stays", "travel_car_rentals", "travel_item_writes", "travel_trips",
              "travel_trip_travellers", "travel_trip_items"]  # fmt: skip


async def test_new_tables_force_rls(pool):
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = ANY($1)", NEW_TABLES
        )
    assert {r["relname"] for r in rows} == set(NEW_TABLES)
    assert all(r["relrowsecurity"] and r["relforcerowsecurity"] for r in rows)


async def test_a_tenant_cannot_read_another_tenants_hotels(backend, pool):
    async with tenant_tx(pool, "platform") as conn:
        assert await conn.fetchval("SELECT count(*) FROM travel_hotels") == 0
    async with tenant_tx(pool, "lumen") as conn:
        assert await conn.fetchval("SELECT count(*) FROM travel_hotels") == 10  # every seeded Lumen property
