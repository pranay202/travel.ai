"""Booking a whole trip on one platform call (Dora): search each part, one itemised read-back with the service fee, one
yes, one trip reference; each reservation lands in its supplier's own tenant (spec: multi-tenant trip packages).

Dates are relative to the seed's today (UTC): on 25 Dec 2026 they are the spec's New York 15 Jan -> Paris 15-20 Jan
-> Rome 20 Jan-1 Feb -> New York 1 Feb. `call` is an inbound platform call (Dora).
"""

import json
from datetime import UTC, datetime, timedelta

from travel_core.db import tenant_tx
from travel_core.tools.text import money
from travel_core.travel.mock import SEED

TODAY = datetime.now(UTC).date()
OUT, ROME, BACK = TODAY + timedelta(21), TODAY + timedelta(26), TODAY + timedelta(38)
SEEDED_TRIPS = [t["reference"] for x in json.loads(SEED.read_text())["tenants"] for t in x.get("trips", [])]
TRAVELLERS = [{"first_name": "Asha", "last_name": "Rao"}, {"first_name": "Vikram", "last_name": "Rao"}]
# Standard fares x 2, PAR-4 Flexible 5 nights, ROM-5 Non-refundable 12 nights (85 %), PAR-ECO Flexible 5 days,
# ROM-MID Saver 12 days (90 %). Prices from the seed catalogue; the agent never computes them.
ITEM_PRICES = [4400000 * 2, 980000 * 2, 4750000 * 2, 1900000 * 5, 3400000 * 12 * 85 // 100, 380000 * 5,
               520000 * 12 * 90 // 100]  # fmt: skip


async def use(call, tool, **args):
    return await call.call(tool, json.dumps(args, default=str))


def agree(call):
    call.heard_agent("That's the whole trip and the total. Shall I book it?")
    call.heard_caller("Yes, book it.")


async def first_flight(call, origin, destination, on):
    found = await use(call, "search_flights", origin=origin, destination=destination, departure_date=on, passengers=2)
    return found["flights"][0]["flight_id"]


async def offer(call, tool, wanted, **args):
    key = "hotels" if tool == "search_hotels" else "cars"
    found = await use(call, tool, **args)
    return next(o["offer_id"] for o in found[key] if wanted in o["offer_id"])


async def held_full_trip(call, email=None):
    flights = [await first_flight(call, "New York", "Paris", OUT), await first_flight(call, "CDG", "Rome", ROME),
               await first_flight(call, "Rome", "New York", BACK)]  # fmt: skip
    hotels = [
        {"offer_id": await offer(call, "search_hotels", "PAR-4", city="Paris", check_in=OUT, nights=5, guests=2),
         "rate_plan": "Flexible"},
        {"offer_id": await offer(call, "search_hotels", "ROM-5", city="Rome", check_in=ROME, nights=12, guests=2),
         "rate_plan": "Non-refundable"},
    ]  # fmt: skip
    cars = [
        {"offer_id": await offer(call, "search_cars", "PAR-ECO", city="Paris", pickup_date=OUT, return_date=ROME),
         "rate_plan": "Flexible"},
        {"offer_id": await offer(call, "search_cars", "ROM-MID", city="Rome", pickup_date=ROME, return_date=BACK),
         "rate_plan": "Saver"},
    ]  # fmt: skip
    extra = {"email": email} if email else {}
    return await use(call, "prepare_trip", flights=[{"flight_id": f, "fare_class": "Standard"} for f in flights],
                     hotels=hotels, cars=cars, travellers=TRAVELLERS, **extra)  # fmt: skip


async def count(pool, tenant, sql, *args):
    async with tenant_tx(pool, tenant) as conn:
        return await conn.fetchval(sql, *args)


async def test_full_trip_one_readback_one_reference(call, pool):
    held = await held_full_trip(call)
    assert held["nothing_changed_yet"] and len(held["items"]) == 7 and held["service_fee"] == "1,998 INR"
    assert held["total_to_pay"] == money(sum(ITEM_PRICES) + 199800, "INR")
    assert "Lumen Villa Borghese" in held["items"][4] and "Non-refundable" in held["items"][4]
    agree(call)
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    ref = done["trip"]["reference"]
    assert done["done"] and done["charged"] == held["total_to_pay"] and len(done["trip"]["items"]) == 7
    q = "SELECT count(*) FROM {} WHERE seller_tenant_id = 'platform' AND seller_reference = $1"
    assert await count(pool, "lumen", q.format("travel_hotel_stays"), ref) == 2
    assert await count(pool, "roadway", q.format("travel_car_rentals"), ref) == 2
    assert await count(pool, "skyline", q.format("travel_bookings"), ref) == 3
    assert await count(pool, "platform", "SELECT count(*) FROM travel_hotel_stays") == 0  # never the seller's rows
    assert await count(pool, "platform", "SELECT service_fee FROM travel_trips WHERE reference = $1", ref) == 199800
    await call.close()
    assert await count(pool, "platform", "SELECT booking_reference FROM conversations WHERE conversation_id = $1",
                       call.conversation_id) == ref  # fmt: skip
    statuses = await count(pool, "platform", "SELECT array_agg(DISTINCT status) FROM supplier_calls "
                           "WHERE conversation_id = $1", call.conversation_id)  # fmt: skip
    assert statuses == ["ok"]


async def test_no_commit_without_yes(call, pool):
    held = await held_full_trip(call)
    assert (await use(call, "commit_booking", confirmation_id=held["confirmation_id"]))["error"] == "not_confirmed"
    assert await count(pool, "platform", "SELECT count(*) FROM travel_trips") == len(
        SEEDED_TRIPS
    )  # the seeded ones only


async def test_commit_trip_retry_resumes_without_duplicates(call, pool, backend, monkeypatch):
    original, failures = backend.execute_item, []

    async def flaky(*args, **kwargs):  # the first hotel (item 4) times out once, after three flights were booked
        if not failures:
            failures.append(1)
            raise ConnectionError("network blip")
        return await original(*args, **kwargs)

    monkeypatch.setattr(backend, "execute_item", flaky)
    held = await held_full_trip(call)
    agree(call)
    first = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert first["error"] == "tool_failed"
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    ref = done["trip"]["reference"]
    q = "SELECT count(*) FROM {} WHERE seller_tenant_id = 'platform' AND status = 'confirmed' AND {} = $1"
    rows = (await count(pool, "skyline", q.format("travel_bookings", "seller_reference"), ref)
            + await count(pool, "lumen", q.format("travel_hotel_stays", "seller_reference"), ref)
            + await count(pool, "roadway", q.format("travel_car_rentals", "seller_reference"), ref))  # fmt: skip
    assert rows == 7
    assert (
        await count(pool, "platform", "SELECT count(*) FROM travel_trips") == len(SEEDED_TRIPS) + 1
    )  # the seeded ones + this one
    assert await count(pool, "platform", "SELECT count(*) FROM travel_trip_items WHERE reference = $1", ref) == 7


async def test_sold_out_item_voids_earlier_items(call, pool, backend):
    held = await held_full_trip(call)
    for guest in ("Someone Else", "Another Guest"):  # Lumen sells both ROM-5 rooms directly meanwhile
        quote = await backend.quote_item("lumen", "hotel", "ROM-5", "Flexible", ROME, BACK, (guest,))
        await backend.execute_item("lumen", quote, f"direct:{guest}")
    agree(call)
    failed = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert failed["error"] == "sold_out" and "Rome" in failed["instruction"]
    assert "Nothing was booked" in failed["instruction"]
    # Rows the platform sold, other than the seeded trips' (the seed runs before every test).
    sold = "SELECT array_agg(status) FROM {} WHERE seller_tenant_id = 'platform' AND NOT seller_reference = ANY($1)"
    skyline = await count(pool, "skyline", sold.format("travel_bookings"), SEEDED_TRIPS)
    lumen = await count(pool, "lumen", sold.format("travel_hotel_stays"), SEEDED_TRIPS)
    assert skyline == ["void"] * 3 and lumen == ["void"]  # the three flights and the Paris hotel were unwound
    assert await count(pool, "roadway", sold.format("travel_car_rentals"), SEEDED_TRIPS) is None  # never reached
    assert await count(pool, "platform", "SELECT count(*) FROM travel_trips") == len(SEEDED_TRIPS)  # no seller trip
    # The failed quote is retired: retrying it would replay the voided reservations by key.
    again = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert again["error"] == "confirmation_expired"


async def test_offer_ids_from_another_call_are_refused(gateway):
    a = await gateway.start_conversation("platform", "inbound")
    b = await gateway.start_conversation("platform", "inbound")
    hotel = await offer(a, "search_hotels", "PAR-4", city="Paris", check_in=OUT, nights=5, guests=2)
    flight = await first_flight(a, "New York", "Paris", OUT)
    for args in ({"hotels": [{"offer_id": hotel, "rate_plan": "Flexible"}]},
                 {"hotels": [{"offer_id": hotel.replace("lumen", "skyline"), "rate_plan": "Flexible"}]},
                 {"flights": [{"flight_id": flight}]}):  # fmt: skip
        refused = await use(b, "prepare_trip", travellers=TRAVELLERS, **args)
        assert refused["error"] == "offer_not_offered", args
    forged = await use(a, "prepare_trip", travellers=TRAVELLERS,
                       hotels=[{"offer_id": hotel.replace("lumen", "roadway"), "rate_plan": "Flexible"}])  # fmt: skip
    assert forged["error"] == "offer_not_offered"  # a supplier id the model made up is never used
    await a.close()
    await b.close()


async def test_supplier_confirmation_does_not_verify(call):
    hotel = await use(call, "find_booking", reference="LHTR4F7A", first_name="Meera", last_name="Pillai")
    assert hotel["error"] == "not_verified"
    flight = await use(call, "find_booking", reference="SDX6PA", first_name="Sana", last_name="Qureshi")
    assert flight["error"] == "verification_locked"  # second failure in a row locks verification


async def test_trip_reference_and_full_name_verify(call):
    wrong = await use(call, "find_booking", reference="HTR4F7", first_name="Meera", last_name="Khan")
    assert wrong["error"] == "not_verified"
    found = await use(call, "find_booking", reference="hotel tango romeo four foxtrot seven", first_name="rohan",
                      last_name="Pillai")  # fmt: skip
    trip = found["trip"]
    assert found["verified"] and trip["reference"] == "HTR4F7" and trip["status"] == "confirmed"
    assert trip["travellers"] == ["Meera Pillai", "Rohan Pillai"] and trip["service_fee"] == "1,998 INR"
    assert [(i["item"], i["kind"]) for i in trip["items"]] == [(1, "hotel")]
    assert "Lumen Saint-Germain" in trip["items"][0]["details"]


async def test_suppliers_never_get_email(call, pool):
    held = await held_full_trip(call, email="asha.rao@example.com")
    agree(call)
    ref = (await use(call, "commit_booking", confirmation_id=held["confirmation_id"]))["trip"]["reference"]
    emails = await count(
        pool,
        "skyline",
        """SELECT array_agg(DISTINCT c.email IS NULL) FROM travel_bookings b
                         JOIN travel_customers c USING (tenant_id, customer_id) WHERE b.seller_reference = $1""",
        ref,
    )
    assert emails == [True]
    assert (
        await count(
            pool,
            "platform",
            """SELECT c.email FROM travel_trips t JOIN travel_customers c
                       USING (tenant_id, customer_id) WHERE t.reference = $1""",
            ref,
        )
        == "asha.rao@example.com"
    )


async def test_skyline_direct_booking_has_no_service_fee(skyline_call):
    flight = await first_flight(skyline_call, "New York", "Paris", OUT)
    held = await use(skyline_call, "prepare_booking", flight_id=flight, fare_class="Standard", passengers=TRAVELLERS)
    assert held["total_to_pay"] == "88,000 INR" and "service_fee" not in held


async def test_a_seller_books_flights_as_a_trip(call):
    flight = await first_flight(call, "New York", "Paris", OUT)
    refused = await use(call, "prepare_booking", flight_id=flight, passengers=TRAVELLERS)
    assert refused["error"] == "use_prepare_trip"
    held = await use(call, "prepare_trip", flights=[{"flight_id": flight, "fare_class": "Flex"}], travellers=TRAVELLERS)
    assert held["total_to_pay"] == money((4400000 + 900000) * 2 + 199800, "INR")


async def test_adding_items_to_verified_trip_charges_no_fee(call, pool):
    await use(call, "find_booking", reference="HTR4F7", first_name="Meera", last_name="Pillai")
    car = await offer(call, "search_cars", "PAR-MID", city="Paris", pickup_date=TODAY + timedelta(20),
                      return_date=TODAY + timedelta(24))  # fmt: skip
    held = await use(call, "prepare_trip", cars=[{"offer_id": car, "rate_plan": "Flexible"}],
                     travellers=[{"first_name": "Meera", "last_name": "Pillai"}])  # fmt: skip
    assert (held["adding_to"], held["service_fee"]) == ("HTR4F7", "0 INR")
    assert held["total_to_pay"] == money(560000 * 4, "INR")
    agree(call)
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert done["trip"]["reference"] == "HTR4F7" and [i["item"] for i in done["trip"]["items"]] == [1, 2]
    assert await count(pool, "platform", "SELECT service_fee FROM travel_trips WHERE reference = 'HTR4F7'") == 199800


async def test_booking_after_a_cancelled_trip_is_a_new_trip(call):
    await use(call, "find_booking", reference="HCX9M3", first_name="Leena", last_name="Joseph")
    car = await offer(call, "search_cars", "PAR-ECO", city="Paris", pickup_date=OUT, return_date=ROME)
    held = await use(call, "prepare_trip", cars=[{"offer_id": car, "rate_plan": "Flexible"}],
                     travellers=[{"first_name": "Leena", "last_name": "Joseph"}])  # fmt: skip
    assert "adding_to" not in held and held["service_fee"] == "999 INR"  # a new trip, with its fee
    agree(call)
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert done["trip"]["reference"] != "HCX9M3" and done["trip"]["status"] == "confirmed"
