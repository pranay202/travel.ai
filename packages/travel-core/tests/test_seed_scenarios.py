"""The end-to-end call scenarios seeded in seed.json behave as docs/E2E-VOICE-SCENARIOS.md says.

Each test is one scripted phone call through the tool gateway (no Deepgram), so if the seed or the pricing rules
drift, the voice test script is caught being wrong here rather than on a live call. Every scenario runs on `call`
(the platform, agent Dora): no live call reaches a supplier.
"""

import json
from datetime import UTC, datetime, timedelta

from travel_core.db import resolve_tenant, tenant_tx


async def use(call, tool, **args):
    return await call.call(tool, json.dumps(args))


TODAY = datetime.now(UTC).date()


def agree(call):
    call.heard_agent("Shall I go ahead?")
    call.heard_caller("Yes, go ahead.")


# --- the seed itself ---


async def test_seed_builds_four_tenants_with_trip_inventory(backend, pool):
    counts = {}
    for tid, table in [("skyline", "travel_flights"), ("lumen", "travel_hotels"), ("roadway", "travel_cars"),
                       ("platform", "travel_trips")]:  # fmt: skip
        async with tenant_tx(pool, tid) as conn:
            counts[tid] = await conn.fetchval(f"SELECT count(*) FROM {table}")
    assert counts["skyline"] >= 9 * 60  # daily schedule + the past flights the departed scenario needs
    assert (counts["lumen"], counts["roadway"], counts["platform"]) == (10, 11, 15)  # + Bangkok, Delhi, Nagpur


async def test_platform_owns_the_real_number(backend, pool):
    assert await resolve_tenant(pool, "+15708322674") == "platform"


async def test_seeded_trip_items_point_at_supplier_rows(backend, pool):
    async with tenant_tx(pool, "platform") as conn:
        item = await conn.fetchrow("SELECT * FROM travel_trip_items WHERE reference='HTR4F7' AND kind='hotel'")
    async with tenant_tx(pool, "lumen") as conn:
        stay = await conn.fetchrow(
            "SELECT * FROM travel_hotel_stays WHERE confirmation=$1", item["supplier_confirmation"]
        )
    assert stay["seller_tenant_id"] == "platform" and stay["seller_reference"] == "HTR4F7"


# --- Flight trips (former Skyline direct bookings, now platform trips with the same references) ---
# Every caller reaches Dora; the airline's fare rules still decide every fee (BUSINESS trip rules 3-4).


async def flight_trip(call, reference, first_name, last_name):
    result = await use(call, "find_booking", reference=reference, first_name=first_name, last_name=last_name)
    assert result.get("verified"), result
    assert [i["kind"] for i in result["trip"]["items"]] == ["flight"]
    return result["trip"]


async def test_standard_change_fee_only_or_fee_plus_fare_difference(call):
    await flight_trip(call, "NVR6P3", "Priya", "Nair")
    options = (await use(call, "search_rebooking_options", item=1))["options"]
    assert [(o["flight_number"], o["cost_to_change"]) for o in options] == [
        ("SK203", "5,400 INR"),  # 4,000 change fee + 1,400 fare difference
        ("SK205", "4,000 INR"),  # change fee only: the new fare is below what was paid
    ]
    held = await use(call, "prepare_change", item=1, flight_id=options[0]["flight_id"])
    assert held["total_to_pay"] == "5,400 INR", held
    agree(call)
    done = await use(call, "commit_change", confirmation_id=held["confirmation_id"])
    assert done["done"] and "SK203" in done["trip"]["items"][0]["details"], done


async def test_basic_cancel_refunds_nothing_and_standard_cancel_keeps_the_fee(gateway):
    basic = await gateway.start_conversation("platform", "inbound")
    await flight_trip(basic, "KJW8T5", "Rahul", "Verma")
    assert (await use(basic, "search_rebooking_options", item=1))["error"] == "not_changeable"
    held = await use(basic, "prepare_cancellation", item=1)
    assert (held["cancellation_fee"], held["refund"]) == ("0 INR", "0 INR")
    await basic.close()

    standard = await gateway.start_conversation("platform", "inbound")
    await flight_trip(standard, "MHX4R7", "Aditi", "Chatterjee")  # any traveller on the trip verifies
    held = await use(standard, "prepare_cancellation")
    # Standard: 7,000 cancel fee per passenger; the 999-per-traveller service fee is kept (not airline-caused).
    assert (held["refund"], held["service_fee_refund"]) == ("76,000 INR", "0 INR"), held
    agree(standard)
    done = await use(standard, "cancel_booking", confirmation_id=held["confirmation_id"])
    assert done["trip"]["status"] == "cancelled"
    await standard.close()


async def test_airline_cancelled_flight_rebooks_or_refunds_for_free(call):
    found = await flight_trip(call, "ZHT5N8", "Kavya", "Iyer")
    status = (await use(call, "get_flight_status", item=1))["flight"]
    assert (status["status"], status["reason"]) == ("cancelled", "a technical issue with the aircraft")
    options = (await use(call, "search_rebooking_options", item=1))["options"]
    assert [(o["flight_number"], o["cost_to_change"]) for o in options] == [("SK203", "0 INR"), ("SK201", "0 INR")]
    refund = await use(call, "prepare_cancellation")
    # Basic, but airline-cancelled: the fare and the service fee both come back.
    assert (refund["refund"], refund["service_fee_refund"]) == ("9,899 INR", "999 INR"), refund  # 8,900 fare + 999
    assert found["status"] == "confirmed"


async def test_departed_and_already_cancelled_bookings_are_refused(gateway):
    departed = await gateway.start_conversation("platform", "inbound")
    await flight_trip(departed, "DPT2W7", "Arjun", "Mehta")
    assert (await use(departed, "prepare_cancellation", item=1))["error"] == "already_departed"
    await departed.close()

    cancelled = await gateway.start_conversation("platform", "inbound")
    found = await flight_trip(cancelled, "CXL9P4", "Neha", "Kapoor")
    assert found["status"] == "cancelled"
    assert (await use(cancelled, "prepare_cancellation"))["error"] == "booking_cancelled"
    await cancelled.close()


async def test_family_of_four_only_sees_flights_with_four_seats(call):
    await flight_trip(call, "FMY4Q8", "Ishita", "Menon")
    options = (await use(call, "search_rebooking_options", item=1))["options"]
    # SK103 the same evening has 3 seats, so it is skipped for the 09:00 flights either side.
    assert [o["flight_number"] for o in options] == ["SK101", "SK101"]
    assert options[0]["cost_to_change"] == "0 INR"  # Flex: free change; 44,000 base < 47,500 paid


async def test_delayed_flight_status_without_a_booking(call):
    flight = (await use(call, "get_flight_status", flight_number="sierra kilo three zero three"))["flight"]
    assert (flight["status"], flight["from"], flight["to"]) == ("delayed", "Rome", "New York")


async def test_two_seat_flight_hidden_from_a_party_of_three(call):
    on = (datetime.now(UTC).date() + timedelta(days=22)).isoformat()  # seed day 22: SK105 has 2 seats
    two = await use(call, "search_flights", origin="New York", destination="Paris", departure_date=on, passengers=2)
    three = await use(call, "search_flights", origin="JFK", destination="CDG", departure_date=on, passengers=3)
    assert [f["flight_number"] for f in two["flights"]] == ["SK101", "SK103", "SK105"]
    assert [f["flight_number"] for f in three["flights"]] == ["SK101", "SK103"]


# --- Platform trips (call +1 570 832 2674, agent Dora): one test per row of the voice script ---


async def trip(call, reference, first_name, last_name):
    result = await use(call, "find_booking", reference=reference, first_name=first_name, last_name=last_name)
    assert result.get("verified"), result
    return result["trip"]


async def test_scenario_HTR4F7_flexible_hotel_moves_or_grows(call):
    found = await trip(call, "HTR4F7", "Rohan", "Pillai")
    assert "Lumen Saint-Germain, Paris, 4 nights" in found["items"][0]["details"]
    later = await use(call, "prepare_hotel_change", item=1, check_in=str(TODAY + timedelta(21)))
    assert (later["total_to_pay"], later["refund"]) == ("0 INR", "0 INR")  # same 4 nights, a day later
    longer = await use(call, "prepare_hotel_change", item=1, nights=5)
    assert longer["total_to_pay"] == "19,000 INR"
    whole = await use(call, "prepare_cancellation")
    assert (whole["refund"], whole["service_fee_refund"]) == ("76,000 INR", "0 INR")


async def test_scenario_HNR8K2_non_refundable_hotel(call):
    await trip(call, "HNR8K2", "Farah", "Khan")
    assert (await use(call, "prepare_hotel_change", item=1, nights=2))["error"] == "not_changeable"
    held = await use(call, "prepare_cancellation", item=1)
    assert (held["cancellation_fee"], held["refund"]) == ("0 INR", "0 INR")


async def test_scenario_HSV3C9_saver_car(call):
    await trip(call, "HSV3C9", "Kabir", "Malhotra")
    held = await use(call, "prepare_cancellation", item=1)
    assert (held["cancellation_fee"], held["refund"]) == ("5,040 INR", "10,080 INR")
    longer = await use(call, "prepare_car_change", item=1, return_date=str(TODAY + timedelta(29)))
    assert (longer["change_fee"], longer["total_to_pay"]) == ("2,000 INR", "7,040 INR")  # fee + one Saver day


async def test_scenario_HDX6P4_airline_cancelled_leg(call):
    found = await trip(call, "HDX6P4", "Imran", "Qureshi")
    assert [i["kind"] for i in found["items"]] == ["flight", "hotel"]
    options = (await use(call, "search_rebooking_options", item=1))["options"]
    assert [(o["flight_number"], o["cost_to_change"]) for o in options] == [("SK203", "0 INR"), ("SK201", "0 INR")]
    whole = await use(call, "prepare_cancellation")
    assert (whole["refund"], whole["service_fee_refund"]) == ("48,298 INR", "1,998 INR")


async def test_scenario_HLT2N5_hotel_tomorrow(call):
    await trip(call, "HLT2N5", "Dev", "Bhatt")
    assert (await use(call, "prepare_hotel_change", item=1, nights=3))["error"] == "too_late_to_change"
    held = await use(call, "prepare_cancellation", item=1)
    assert (held["cancellation_fee"], held["refund"]) == ("9,500 INR", "9,500 INR")


async def test_scenario_HCX9M3_already_cancelled(call):
    found = await trip(call, "HCX9M3", "Leena", "Joseph")
    assert found["status"] == "cancelled"
    assert (await use(call, "prepare_cancellation"))["error"] == "booking_cancelled"


async def test_scenario_full_trip_new_york_paris_rome(call):
    """The demo booking: 3 flights, 2 hotels, 2 cars for two travellers, one read-back, one reference."""
    out, rome, back = (str(TODAY + timedelta(n)) for n in (21, 26, 38))

    async def first(tool, key, **args):
        return (await use(call, tool, **args))[key][0]

    flights = [await first("search_flights", "flights", origin="New York", destination="Paris", departure_date=out,
                           passengers=2),
               await first("search_flights", "flights", origin="Paris", destination="Rome", departure_date=rome,
                           passengers=2),
               await first("search_flights", "flights", origin="Rome", destination="New York", departure_date=back,
                           passengers=2)]  # fmt: skip
    assert [f["flight_number"] for f in flights] == ["SK101", "SK201", "SK301"]
    paris = await use(call, "search_hotels", city="Paris", check_in=out, nights=5, guests=2)
    rome_hotels = await use(call, "search_hotels", city="Rome", check_in=rome, nights=12, guests=2)
    cars_paris = await use(call, "search_cars", city="Paris", pickup_date=out, return_date=rome)
    cars_rome = await use(call, "search_cars", city="Rome", pickup_date=rome, return_date=back)
    held = await use(
        call, "prepare_trip",
        flights=[{"flight_id": f["flight_id"], "fare_class": "Standard"} for f in flights],
        hotels=[{"offer_id": paris["hotels"][1]["offer_id"], "rate_plan": "Flexible"},
                {"offer_id": rome_hotels["hotels"][2]["offer_id"], "rate_plan": "Non-refundable"}],
        cars=[{"offer_id": cars_paris["cars"][0]["offer_id"], "rate_plan": "Flexible"},
              {"offer_id": cars_rome["cars"][1]["offer_id"], "rate_plan": "Saver"}],
        travellers=[{"first_name": "Asha", "last_name": "Rao"}, {"first_name": "Vikram", "last_name": "Rao"}],
    )  # fmt: skip
    assert (len(held["items"]), held["service_fee"], held["total_to_pay"]) == (7, "1,998 INR", "721,558 INR")
    agree(call)
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert done["done"] and len(done["trip"]["reference"]) == 6 and done["charged"] == "721,558 INR"


async def test_scenario_new_traveller_books_nagpur_to_bangkok_via_delhi(call):
    """A first-time caller with no history buys a whole trip: four legs through Delhi, a Bangkok hotel and car.

    Nagpur has no direct Bangkok service, so each direction is a feeder plus a long leg; the connection in Delhi is
    over two hours each way, which is what makes these four legs sellable as one trip.
    """
    out, back = (str(TODAY + timedelta(n)) for n in (21, 25))

    async def leg(origin, destination, on, number):
        offered = (await use(call, "search_flights", origin=origin, destination=destination, departure_date=on,
                             passengers=1))["flights"]  # fmt: skip
        return next(f for f in offered if f["flight_number"] == number)

    legs = [await leg("Nagpur", "Delhi", out, "SK401"), await leg("Delhi", "Bangkok", out, "SK411"),
            await leg("Bangkok", "Delhi", back, "SK412"), await leg("Delhi", "Nagpur", back, "SK402")]  # fmt: skip
    hotels = (await use(call, "search_hotels", city="Bangkok", check_in=out, nights=4, guests=1))["hotels"]
    cars = (await use(call, "search_cars", city="Bangkok", pickup_date=out, return_date=back))["cars"]
    assert [h["name"] for h in hotels] == ["Lumen Silom", "Lumen Sukhumvit", "Lumen Riverside"]  # cheapest stars first
    assert cars[0]["category"] == "Economy"
    held = await use(
        call, "prepare_trip",
        flights=[{"flight_id": f["flight_id"], "fare_class": "Standard"} for f in legs],
        hotels=[{"offer_id": hotels[1]["offer_id"], "rate_plan": "Flexible"}],
        cars=[{"offer_id": cars[0]["offer_id"], "rate_plan": "Flexible"}],
        travellers=[{"first_name": "Aarav", "last_name": "Deshmukh"}],
    )  # fmt: skip
    assert (len(held["items"]), held["service_fee"], held["total_to_pay"]) == (6, "999 INR", "94,999 INR")
    agree(call)
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert done["done"] and len(done["trip"]["reference"]) == 6 and done["charged"] == "94,999 INR"


async def test_nagpur_airport_car_can_be_added_at_home(call):
    """The cab to Nagpur airport: Roadway holds Nagpur cars, so it goes on the same trip as the flights."""
    pickup, drop = (str(TODAY + timedelta(n)) for n in (21, 25))
    cars = (await use(call, "search_cars", city="Nagpur", pickup_date=pickup, return_date=drop))["cars"]
    assert [c["category"] for c in cars] == ["Economy", "Midsize"]
