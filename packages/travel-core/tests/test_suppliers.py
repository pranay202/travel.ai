"""The supplier hop: the only path by which a seller acts inside a supplier's tenant (CONSTRAINTS #2 amendment).

Both halves of the contract are checked, each in its own tenant (the seller's travel_suppliers row, the supplier's
partner_grants row), and every hop leaves a supplier_calls audit row in the seller's tenant without blocking.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from travel_core.db import tenant_tx
from travel_core.tools.suppliers import SupplierHop
from travel_core.travel.backend import Passenger, TravelError
from travel_core.travel.trips import TripStore

DAY = datetime.now(UTC).date() + timedelta(days=20)


class Spawner:
    """Collects the audit coroutines instead of running them, so a test can see the hop did not wait for them."""

    def __init__(self):
        self.pending = []

    def __call__(self, coro):
        self.pending.append(coro)

    async def run(self):
        await asyncio.gather(*self.pending)
        self.pending.clear()


def hop_for(pool, backend, spawn, seller="platform"):
    return SupplierHop(pool, backend, TripStore(pool), seller, uuid.uuid4(), spawn)


async def audit(pool, hop):
    async with tenant_tx(pool, hop.seller) as conn:
        rows = await conn.fetch(
            "SELECT supplier_tenant_id, action, status FROM supplier_calls WHERE conversation_id = $1 ORDER BY seq",
            hop.conversation_id,
        )
    return [tuple(r) for r in rows]


async def test_hop_searches_a_granted_supplier(pool, backend):
    spawn = Spawner()
    hop = hop_for(pool, backend, spawn)
    assert await hop.suppliers("hotel") == ["lumen"]
    offers = await hop.call("lumen", "hotel", "search", "search_hotels", "Paris", DAY, 2, 1)
    assert [o.hotel_id for o in offers] == ["PAR-3", "PAR-4", "PAR-5"]
    await spawn.run()
    assert await audit(pool, hop) == [("lumen", "search", "ok")]


async def test_hop_refuses_supplier_not_in_seller_list(pool, backend):
    async with tenant_tx(pool, "platform") as conn:
        await conn.execute("DELETE FROM travel_suppliers WHERE supplier_tenant_id = 'lumen'")
    spawn = Spawner()
    hop = hop_for(pool, backend, spawn)
    with pytest.raises(TravelError) as e:
        await hop.call("lumen", "hotel", "search", "search_hotels", "Paris", DAY, 2, 1)
    assert e.value.code == "supplier_not_granted"
    await spawn.run()
    assert await audit(pool, hop) == [("lumen", "search", "supplier_not_granted")]


async def test_hop_refuses_a_supplier_listed_for_another_kind(pool, backend):
    spawn = Spawner()
    with pytest.raises(TravelError) as e:  # Roadway supplies cars, not hotels
        await hop_for(pool, backend, spawn).call("roadway", "hotel", "search", "search_hotels", "Paris", DAY, 2, 1)
    assert e.value.code == "supplier_not_granted"
    await spawn.run()


async def test_hop_refuses_without_supplier_grant(pool, backend):
    async with tenant_tx(pool, "lumen") as conn:
        await conn.execute("DELETE FROM partner_grants WHERE seller_tenant_id = 'platform'")
    spawn = Spawner()
    hop = hop_for(pool, backend, spawn)
    with pytest.raises(TravelError) as e:  # the seller's own list still names Lumen; Lumen's consent is gone
        await hop.call("lumen", "hotel", "search", "search_hotels", "Paris", DAY, 2, 1)
    assert e.value.code == "supplier_not_granted"
    await spawn.run()
    assert await audit(pool, hop) == [("lumen", "search", "supplier_not_granted")]


async def test_hop_only_runs_backend_supplier_methods(pool, backend):
    with pytest.raises(ValueError):
        await hop_for(pool, backend, Spawner()).call("lumen", "hotel", "x", "seed")


async def test_hop_writes_audit_row_without_blocking(pool, backend):
    spawn = Spawner()
    hop = hop_for(pool, backend, spawn)
    await hop.call("roadway", "car", "search", "search_cars", "Rome", DAY, DAY + timedelta(3))
    assert await audit(pool, hop) == []  # the reply came back before the audit row was written
    await spawn.run()
    assert await audit(pool, hop) == [("roadway", "search", "ok")]
    async with tenant_tx(pool, "roadway") as conn:  # the audit lives with the seller, not the supplier
        assert await conn.fetchval("SELECT count(*) FROM supplier_calls") == 0


async def test_flight_methods_check_grant_when_seller_given(backend):
    with pytest.raises(TravelError) as e:
        await backend.search_flights("skyline", "JFK", "CDG", DAY, 1, 3, seller="lumen")
    assert e.value.code == "supplier_not_granted"
    flights = await backend.search_flights("skyline", "JFK", "CDG", DAY, 1, 3, seller="platform")
    assert [f.flight_number for f in flights] == ["SK101", "SK103", "SK105"]
    assert len(await backend.fare_rules("skyline", seller="platform")) == 3


async def test_a_seller_only_reaches_flight_bookings_it_sold(backend):
    assert await backend.get_booking("skyline", "QTX7M9", seller="platform") is None  # a direct Skyline booking
    leg = await backend.get_booking("skyline", "SDX6PA", seller="platform")  # HDX6P4's SK205 leg
    assert leg.flight.flight_number == "SK205"
    with pytest.raises(TravelError) as e:
        await backend.quote_cancel("skyline", "QTX7M9", seller="platform")
    assert e.value.code == "booking_not_found"


async def booked_leg(backend, pool, key, seller_reference="HTEST2"):
    flights = await backend.search_flights("skyline", "CDG", "FCO", DAY, 2, 3, seller="platform")
    travellers = (Passenger("Asha", "Rao"), Passenger("Vikram", "Rao"))
    quote = await backend.quote_booking("skyline", flights[0].flight_id, "Standard", travellers,
                                        "asha@example.com", None, seller="platform")  # fmt: skip
    return flights[0], await backend.execute("skyline", quote, key, seller="platform",
                                             seller_reference=seller_reference)  # fmt: skip


async def test_execute_with_seller_records_seller_reference(backend, pool):
    flight, booking = await booked_leg(backend, pool, "conv:conf:0")
    async with tenant_tx(pool, "skyline") as conn:
        row = await conn.fetchrow("SELECT * FROM travel_bookings WHERE reference = $1", booking.reference)
        email = await conn.fetchval("SELECT email FROM travel_customers WHERE customer_id = $1", row["customer_id"])
    assert (row["seller_tenant_id"], row["seller_reference"]) == ("platform", "HTEST2")
    assert email is None  # suppliers never get the caller's email (BUSINESS trip rule 9)


async def test_void_booking_same_key_prefix_within_30_minutes(backend, pool):
    flight, mine = await booked_leg(backend, pool, "conv:conf:0")
    _, other = await booked_leg(backend, pool, "conv:other:0")
    seats_before = (await backend.find_flight("skyline", flight.flight_number, DAY)).seats_left
    await backend.void_booking("skyline", mine.reference, "conv:conf", seller="platform")
    await backend.void_booking("skyline", mine.reference, "conv:conf", seller="platform")  # twice is a no-op
    voided = await backend.get_booking("skyline", mine.reference, seller="platform")
    assert voided.status == "void"
    assert (await backend.find_flight("skyline", flight.flight_number, DAY)).seats_left == seats_before + 2
    with pytest.raises(TravelError) as e:
        await backend.void_booking("skyline", other.reference, "conv:conf", seller="platform")
    assert e.value.code == "void_refused"
    async with tenant_tx(pool, "skyline") as conn:
        await conn.execute(
            "UPDATE travel_bookings SET created_at = now() - interval '31 minutes' WHERE reference = $1",
            other.reference,
        )
    with pytest.raises(TravelError) as e:
        await backend.void_booking("skyline", other.reference, "conv:other", seller="platform")
    assert e.value.code == "void_refused"
