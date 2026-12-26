"""Cards are built from real tool results (the shared `call`: a platform conversation), so a change to a tool's shape
breaks here and not on the page."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from traveller_web.cards import card_for

DAY = datetime.now(UTC).date() + timedelta(21)


async def use(call, tool, **args):
    return await call.call(tool, json.dumps(args, default=str))


def agree(call):
    call.heard_agent("That's everything. Shall I go ahead?")
    call.heard_caller("Yes, go ahead.")


def no_internals(card, *results):
    """Confirmation ids and instructions are for the model only."""
    shown = json.dumps(card)
    assert "instruction" not in shown and "offer_id" not in shown
    assert all(r["confirmation_id"] not in shown for r in results if "confirmation_id" in r)


async def test_a_trip_from_search_to_booked_to_cancelled(call):
    flights = await use(call, "search_flights", origin="New York", destination="Paris", departure_date=DAY)
    card = card_for("search_flights", flights)
    first = card["items"][0]
    assert first["title"] == "New York to Paris" and len(card["items"]) == len(flights["flights"])
    assert first["choices"][0]["amount"].startswith("₹")
    number = flights["flights"][0]["flight_number"]
    assert number in first["choices"][0]["say"] and first["choices"][0]["label"] in first["choices"][0]["say"]
    no_internals(card)

    hotels = await use(call, "search_hotels", city="Paris", check_in=DAY, nights=3, guests=1)
    card = card_for("search_hotels", hotels)
    assert "3 nights from" in card["items"][0]["details"][1] and card["items"][0]["choices"]
    no_internals(card)
    cars = await use(call, "search_cars", city="Paris", pickup_date=DAY, return_date=DAY + timedelta(3))
    assert card_for("search_cars", cars)["items"][0]["choices"][0]["say"].startswith("I'd like the ")

    held = await use(
        call, "prepare_trip", travellers=[{"first_name": "Asha", "last_name": "Rao"}],
        flights=[{"flight_id": flights["flights"][0]["flight_id"], "fare_class": "Flex"}],
        hotels=[{"offer_id": hotels["hotels"][0]["offer_id"], "rate_plan": "Flexible"}],
    )  # fmt: skip
    quote = card_for("prepare_trip", held)
    assert quote["kind"] == "quote" and quote["lines"][-1] == "For Asha Rao"
    assert quote["amounts"][-1] == ["Total to pay", "₹" + held["total_to_pay"].removesuffix(" INR")]
    assert not any("INR" in line for line in quote["lines"])
    no_internals(quote, held)

    agree(call)
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    booked = card_for("commit_booking", done)
    assert booked["kind"] == "trip" and booked["reference"] == done["trip"]["reference"]
    assert booked["travellers"] == ["Asha Rao"] and len(booked["lines"]) == 2

    held = await use(call, "prepare_change", item=1, flight_id=(await use(
        call, "search_rebooking_options", item=1))["options"][0]["flight_id"])  # fmt: skip
    lines = card_for("prepare_change", held)["lines"]
    assert lines[0].startswith("From: Flight SK") and lines[1].startswith("To: Flight SK")

    held = await use(call, "prepare_cancellation")
    quote = card_for("prepare_cancellation", held)
    assert quote["title"] == "Ready to cancel" and "Refund" in [a[0] for a in quote["amounts"]]
    agree(call)
    gone = card_for("cancel_booking", await use(call, "cancel_booking", confirmation_id=held["confirmation_id"]))
    assert gone["status"] == "cancelled" and {line["status"] for line in gone["lines"]} == {"cancelled"}


async def test_finding_a_disrupted_trip_and_its_options(call):
    found = await use(call, "find_booking", reference="ZHT5N8", first_name="Kavya", last_name="Iyer")
    assert card_for("find_booking", found)["reference"] == "ZHT5N8"
    status = card_for("get_flight_status", await use(call, "get_flight_status", item=1))
    assert status["status"] == "cancelled" and "technical issue" in status["details"][-1]
    options = card_for("search_rebooking_options", await use(call, "search_rebooking_options", item=1))
    assert options["items"][0]["choices"][0] | {"say": ""} == {"label": "To change", "amount": "₹0", "say": ""}


async def test_errors_and_contact_tools_show_nothing(call):
    wrong = await use(call, "find_booking", reference="ZHT5N8", first_name="Not", last_name="Me")
    assert wrong["error"] and card_for("find_booking", wrong) is None
    await use(call, "find_booking", reference="ZHT5N8", first_name="Kavya", last_name="Iyer")
    saved = await use(call, "save_contact", email="someone@example.com")
    assert "email_spelled" in saved and card_for("save_contact", saved) is None


@pytest.mark.parametrize("tool", ["search_flights", "search_hotels", "search_cars", "search_rebooking_options"])
def test_no_card_for_an_empty_search(tool):
    empty = {"flights": [], "hotels": [], "cars": [], "options": []}
    assert card_for(tool, empty) is None
