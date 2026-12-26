"""Seller-side trip store (the platform): supplier list, service fee setting, trips, items and their status."""

from travel_core.db import tenant_tx
from travel_core.travel.backend import REFERENCE_ALPHABET, Passenger, TripItem
from travel_core.travel.trips import TripStore

SEEDED = {"HTR4F7", "HNR8K2", "HSV3C9", "HDX6P4", "HLT2N5", "HCX9M3"}
TRAVELLERS = (Passenger("Asha", "Rao"), Passenger("Vikram", "Rao"))


def item(position, kind="hotel", supplier="lumen", confirmation="LTEST000", amount=100000):
    return TripItem(position, kind, supplier, confirmation, {"name": "Test"}, amount, "confirmed")


async def new_trip(store, key="conv:conf", items=None):
    return await store.create_trip("platform", await store.new_reference("platform"), TRAVELLERS, None, None,
                                   199800, items or [item(0), item(1, "car", "roadway", "RTEST000")], key)  # fmt: skip


async def test_suppliers_lists_only_this_sellers_rows(pool, backend):
    store = TripStore(pool)
    assert await store.suppliers("platform", "hotel") == ["lumen"]
    assert await store.suppliers("platform", "flight") == ["skyline"]
    assert await store.suppliers("skyline", "hotel") == []


async def test_service_fee_setting(pool, backend):
    store = TripStore(pool)
    assert await store.service_fee_per_traveller("platform") == 99900
    assert await store.service_fee_per_traveller("skyline") == 0


async def test_create_and_get_trip_round_trip(pool, backend):
    store = TripStore(pool)
    made = await new_trip(store)
    got = await store.get_trip("platform", made.reference)
    assert got == made
    assert (got.status, got.version, got.service_fee, got.service_fee_refunded) == ("confirmed", 1, 199800, False)
    assert got.travellers == TRAVELLERS and [i.kind for i in got.items] == ["hotel", "car"]
    async with tenant_tx(pool, "platform") as conn:
        lead = await conn.fetchrow("SELECT * FROM travel_customers WHERE customer_id = $1::uuid", got.customer_id)
    assert (lead["first_name"], lead["last_name"]) == ("Asha", "Rao")  # the lead traveller is the customer
    async with tenant_tx(pool, "lumen") as conn:  # seller rows never land in a supplier's tenant
        assert await conn.fetchval("SELECT count(*) FROM travel_trips") == 0


async def test_seeded_trip_reads_back(pool, backend):
    trip = await TripStore(pool).get_trip("platform", "HDX6P4")
    assert [(i.kind, i.supplier_tenant_id) for i in trip.items] == [("flight", "skyline"), ("hotel", "lumen")]
    assert trip.service_fee == 2 * 99900 and trip.items[0].summary["flight_number"] == "SK205"
    assert trip.items[0].summary["departs_at"].endswith("+00:00")  # sortable start, for the console
    assert await TripStore(pool).get_trip("skyline", "HDX6P4") is None  # another tenant cannot see it


async def test_trip_status_follows_items(pool, backend):
    store = TripStore(pool)
    trip = await new_trip(store)
    partly = await store.update_item("platform", trip.reference, 0, status="cancelled")
    assert (partly.status, partly.version) == ("partly_cancelled", 2)
    changed = await store.update_item("platform", trip.reference, 1, status="changed", amount_paid=150000,
                                      summary={"name": "Changed"})  # fmt: skip
    assert changed.status == "partly_cancelled" and changed.items[1].amount_paid == 150000
    done = await store.update_item("platform", trip.reference, 1, status="cancelled")
    assert done.status == "cancelled"
    refunded = await store.refund_service_fee("platform", trip.reference)
    assert refunded.service_fee_refunded and refunded.service_fee == 199800


async def test_add_items_continues_the_numbering(pool, backend):
    store = TripStore(pool)
    trip = await new_trip(store)
    more = await store.add_items("platform", trip.reference, [item(0, "car", "roadway", "RMORE000")])
    assert [i.position for i in more.items] == [0, 1, 2] and more.service_fee == trip.service_fee


async def test_new_reference_alphabet_and_uniqueness(pool, backend):
    store = TripStore(pool)
    refs = {await store.new_reference("platform") for _ in range(30)}
    assert all(len(r) == 6 and set(r) <= set(REFERENCE_ALPHABET) for r in refs)
    assert not refs & SEEDED


async def test_trip_for_key_returns_first_trip(pool, backend):
    store = TripStore(pool)
    assert await store.trip_for_key("platform", "conv:conf") is None
    trip = await new_trip(store)
    assert await store.trip_for_key("platform", "conv:conf") == trip
    assert await store.trip_for_key("skyline", "conv:conf") is None
