"""Changing and cancelling one item of a platform trip, or the whole trip, on the seeded trips (seed.json).

Each item's fee or refund comes from its own supplier's rules; the seller's ₹999-per-traveller service fee is kept
on cancellation unless an airline cancelled a flight on the trip (BUSINESS trip rules 3-6 and 10).
"""

import json

from travel_core.db import tenant_tx

TRAVELLER = {"HTR4F7": ("Meera", "Pillai"), "HNR8K2": ("Farah", "Khan"), "HSV3C9": ("Kabir", "Malhotra"),
             "HDX6P4": ("Sana", "Qureshi"), "HLT2N5": ("Dev", "Bhatt"), "HCX9M3": ("Leena", "Joseph")}  # fmt: skip


async def use(call, tool, **args):
    return await call.call(tool, json.dumps(args, default=str))


async def verify(call, reference):
    first, last = TRAVELLER[reference]
    found = await use(call, "find_booking", reference=reference, first_name=first, last_name=last)
    assert found.get("verified"), found
    return found["trip"]


def agree(call):
    call.heard_agent("Shall I go ahead?")
    call.heard_caller("Yes please.")


async def test_flexible_hotel_date_change_charges_difference(call):
    await verify(call, "HTR4F7")
    held = await use(call, "prepare_hotel_change", item=1, nights=5)
    assert held["total_to_pay"] == "19,000 INR" and held["refund"] == "0 INR"  # one more PAR-4 Flexible night
    agree(call)
    done = await use(call, "commit_change", confirmation_id=held["confirmation_id"])
    item = done["trip"]["items"][0]
    assert (item["status"], done["charged"]) == ("changed", "19,000 INR") and "5 nights" in item["details"]


async def test_non_refundable_hotel_change_refused(call):
    await verify(call, "HNR8K2")
    assert (await use(call, "prepare_hotel_change", item=1, nights=4))["error"] == "not_changeable"


async def test_non_refundable_hotel_cancel_refunds_zero(call):
    await verify(call, "HNR8K2")
    held = await use(call, "prepare_cancellation", item=1)
    assert (held["cancellation_fee"], held["refund"]) == ("0 INR", "0 INR")
    whole = await use(call, "prepare_cancellation")
    assert (whole["refund"], whole["service_fee_refund"]) == ("0 INR", "0 INR")  # the fee is kept too


async def test_saver_car_cancel_costs_one_day(call):
    await verify(call, "HSV3C9")
    held = await use(call, "prepare_cancellation", item=1)
    assert (held["cancellation_fee"], held["refund"]) == ("5,040 INR", "10,080 INR")  # 5,600 x 90 %
    agree(call)
    done = await use(call, "cancel_booking", confirmation_id=held["confirmation_id"])
    assert done["refund"] == "10,080 INR" and done["trip"]["status"] == "cancelled"


async def test_hotel_inside_48h_change_refused_cancel_first_night(call):
    await verify(call, "HLT2N5")
    assert (await use(call, "prepare_hotel_change", item=1, nights=3))["error"] == "too_late_to_change"
    held = await use(call, "prepare_cancellation", item=1)
    assert (held["cancellation_fee"], held["refund"]) == ("9,500 INR", "9,500 INR")  # the first ROM-3 night


async def test_airline_cancelled_leg_rebooks_free(call):
    trip = await verify(call, "HDX6P4")
    assert trip["items"][0]["kind"] == "flight" and "SK205" in trip["items"][0]["details"]
    status = await use(call, "get_flight_status", item=1)
    assert status["flight"]["status"] == "cancelled"
    options = (await use(call, "search_rebooking_options", item=1))["options"]
    assert options and {o["cost_to_change"] for o in options} == {"0 INR"}
    held = await use(call, "prepare_change", item=1, flight_id=options[0]["flight_id"])
    assert held["total_to_pay"] == "0 INR"
    agree(call)
    done = await use(call, "commit_change", confirmation_id=held["confirmation_id"])
    assert options[0]["flight_number"] in done["trip"]["items"][0]["details"]


async def test_whole_trip_cancel_refunds_fee_only_if_airline_cancelled(call, gateway, pool):
    await verify(call, "HDX6P4")
    held = await use(call, "prepare_cancellation")
    # SK205 full refund (airline cancelled) 17,800 + ROM-3 Flexible 28,500 (more than 48 h out) + the 1,998 fee.
    assert (held["service_fee_refund"], held["refund"]) == ("1,998 INR", "48,298 INR") and len(held["items"]) == 2
    agree(call)
    done = await use(call, "cancel_booking", confirmation_id=held["confirmation_id"])
    assert done["trip"]["status"] == "cancelled" and done["refund"] == "48,298 INR"
    async with tenant_tx(pool, "platform") as conn:
        assert await conn.fetchval("SELECT service_fee_refunded FROM travel_trips WHERE reference = 'HDX6P4'")

    other = await gateway.start_conversation("platform", "inbound")
    await verify(other, "HTR4F7")
    kept = await use(other, "prepare_cancellation")
    assert (kept["service_fee_refund"], kept["refund"]) == ("0 INR", "76,000 INR")  # 4 Flexible nights back, fee kept
    await other.close()


async def test_cancelled_trip_says_so(call):
    trip = await verify(call, "HCX9M3")
    assert trip["status"] == "cancelled"
    assert (await use(call, "prepare_cancellation"))["error"] == "booking_cancelled"


async def test_item_number_required_for_trip_changes(call):
    await verify(call, "HDX6P4")
    options = await use(call, "search_rebooking_options")
    assert options["error"] == "item_required"
    assert (await use(call, "prepare_change", flight_id="SK203-0101"))["error"] == "item_required"
    assert (await use(call, "prepare_hotel_change", item=1, nights=2))["error"] == "wrong_item_kind"  # item 1 flies
    assert (await use(call, "prepare_cancellation", item=9))["error"] == "item_not_found"


async def test_change_goes_to_the_items_supplier_only(call, pool):
    await verify(call, "HSV3C9")
    held = await use(call, "prepare_car_change", item=1, category="SUV")
    assert "SUV" in held["to"]
    agree(call)
    done = await use(call, "commit_change", confirmation_id=held["confirmation_id"])
    assert "SUV" in done["trip"]["items"][0]["details"]
    async with tenant_tx(pool, "roadway") as conn:
        car = await conn.fetchrow("SELECT car_id, version FROM travel_car_rentals WHERE confirmation = 'RHSV3C9A'")
    async with tenant_tx(pool, "lumen") as conn:
        touched = await conn.fetchval("SELECT count(*) FROM travel_hotel_stays WHERE version > 1")
    assert (car["car_id"], car["version"], touched) == ("PAR-SUV", 2, 0)


async def test_flight_status_by_number_asks_the_sellers_airline(call):
    status = await use(call, "get_flight_status", flight_number="sierra kilo two zero five")
    assert (status["flight"]["flight_number"], status["flight"]["from"]) == ("SK205", "Paris")
