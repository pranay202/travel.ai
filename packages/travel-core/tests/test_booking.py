"""New bookings, full-name verification, the call record, tenant lookup and demo history (H-022)."""

import json

import pytest

from travel_core.db import resolve_tenant, tenant_tx
from travel_core.tools.definitions import function_definitions
from travel_core.travel.mock import REFERENCE_ALPHABET, REFERENCE_LENGTH

# Direct Skyline sales (test-only agent and bookings, travel_core.testing.skyline_direct).
pytestmark = pytest.mark.usefixtures("skyline_direct")


@pytest.fixture
def call(skyline_call):
    """New flight-only bookings are Skyline selling its own flights directly (no service fee)."""
    return skyline_call


async def use(call, tool, **args):
    return await call.call(tool, json.dumps(args))


def agree(call, words="Yes, book it."):
    call.heard_agent("That's two seats on the Flex fare. Shall I book it?")
    call.heard_caller(words)


async def held_booking(call, passengers=(("Ravi", "Kumar"), ("Meena", "Kumar")), fare="Flex", **extra):
    flights = await use(call, "search_flights", origin="New York", destination="CDG", passengers=len(passengers))
    flight = flights["flights"][0]
    held = await use(call, "prepare_booking", flight_id=flight["flight_id"], fare_class=fare,
                     passengers=[{"first_name": f, "last_name": la} for f, la in passengers], **extra)  # fmt: skip
    return flight, held


# --- verification needs the full name ---


async def test_any_passenger_full_name_verifies(call):
    result = await use(call, "find_booking", reference="QTX7M9", first_name="Leela", last_name="D'Souza")
    assert result["verified"]


async def test_surname_alone_is_not_enough(call):
    wrong_first = await use(call, "find_booking", reference="QTX7M9", first_name="Priya", last_name="D'Souza")
    assert wrong_first["error"] == "not_verified"
    no_first = await use(call, "find_booking", reference="QTX7M9", first_name="", last_name="D'Souza")
    assert no_first["error"] == "invalid_arguments"


# --- search ---


async def test_search_by_city_or_code_with_fares_per_class(call):
    by_city = await use(call, "search_flights", origin="new york", destination="Paris")
    by_code = await use(call, "search_flights", origin="JFK", destination="cdg")
    assert [f["flight_id"] for f in by_city["flights"]] == [f["flight_id"] for f in by_code["flights"]]
    first = by_city["flights"][0]
    assert first["flight_number"] == "SK101"
    # Flex adds 9,000; Basic and Standard differ in their rules, not their price.
    assert first["price_per_person"] == {"Basic": "44,000 INR", "Standard": "44,000 INR", "Flex": "53,000 INR"}
    assert {f["fare"] for f in by_city["fare_classes"]} == {"Basic", "Standard", "Flex"}


async def test_search_respects_seats_and_unknown_routes(call):
    assert (await use(call, "search_flights", origin="New York", destination="Rome"))["flights"] == []  # no direct
    # SK103 has 3 seats: a party of 4 must not see it.
    big = await use(call, "search_flights", origin="New York", destination="Paris", passengers=4)
    assert "SK103" not in {f["flight_number"] for f in big["flights"]}


# --- booking: the reference is generated, never asked ---


def test_no_booking_tool_takes_a_reference():
    tools = {f["name"]: f["parameters"] for f in function_definitions()}
    for name in ("search_flights", "prepare_booking", "commit_booking"):
        assert "reference" not in json.dumps(tools[name]), name
    passengers = tools["prepare_booking"]["properties"]["passengers"]
    assert passengers["type"] == "array"
    assert passengers["items"]["required"] == ["first_name", "last_name"]


async def test_full_booking_generates_a_reference(call, pool):
    flight, held = await held_booking(call)
    assert held["nothing_changed_yet"] and held["total_to_pay"] == "106,000 INR"  # (44,000 + 9,000) x 2
    assert held["passengers"] == ["Ravi Kumar", "Meena Kumar"]
    agree(call)
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    reference = done["booking"]["reference"]
    assert done["done"] and done["charged"] == "106,000 INR" and "phonetic" in done["instruction"]
    assert len(reference) == REFERENCE_LENGTH and set(reference) <= set(REFERENCE_ALPHABET)
    async with tenant_tx(pool, "skyline") as conn:
        booking = await conn.fetchrow("SELECT * FROM travel_bookings WHERE reference = $1", reference)
        customer = await conn.fetchrow("SELECT * FROM travel_customers WHERE customer_id = $1", booking["customer_id"])
        seats = await conn.fetchval("SELECT seats_left FROM travel_flights WHERE flight_id = $1", flight["flight_id"])
    assert (booking["fare_class"], booking["fare_paid"]) == ("Flex", 5300000)
    assert (customer["first_name"], customer["last_name"]) == ("Ravi", "Kumar")
    assert seats == 9 - 2
    # They made it on this call, so it counts as theirs for follow-up questions.
    assert (await use(call, "get_fare_rules"))["fare"] == "Flex"


async def test_booking_needs_a_spoken_yes_and_writes_once(call, pool):
    _, held = await held_booking(call, passengers=(("Asha", "Rao"),), fare="")
    assert held["fare"] == "Basic"  # no fare named = the cheapest (Basic and Standard tie; Basic sorts first)
    refused = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert refused["error"] == "not_confirmed"
    agree(call)
    first = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    again = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert first == again
    async with tenant_tx(pool, "skyline") as conn:
        n = await conn.fetchval("SELECT count(*) FROM travel_passengers WHERE last_name = 'Rao'")
    assert n == 1


async def test_only_searched_flights_and_real_fares_can_be_booked(call):
    invented = await use(call, "prepare_booking", flight_id="SK101-0101",
                         passengers=[{"first_name": "A", "last_name": "B"}])  # fmt: skip
    assert invented["error"] == "flight_not_offered"
    _, held = await held_booking(call, fare="Business")
    assert held["error"] == "unknown_fare" and "Standard" in held["instruction"]


async def test_an_email_on_file_links_the_existing_customer(call, pool):
    async with tenant_tx(pool, "skyline") as conn:
        known = await conn.fetchval(
            """INSERT INTO travel_customers (tenant_id, first_name, last_name, email)
               VALUES ('skyline', 'Ravi', 'Kumar', 'ravi@example.com') RETURNING customer_id"""
        )
    _, held = await held_booking(call, passengers=(("Ravi", "Kumar"),), email="Ravi@Example.com")
    agree(call)
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    async with tenant_tx(pool, "skyline") as conn:
        owner = await conn.fetchval(
            "SELECT customer_id FROM travel_bookings WHERE reference = $1", done["booking"]["reference"]
        )
    assert owner == known


async def test_audit_trail_holds_no_names_or_emails(call, pool):
    _, held = await held_booking(call, email="ravi@example.com")
    await call.close()
    async with tenant_tx(pool, "skyline") as conn:
        args = await conn.fetchval(
            "SELECT args FROM tool_calls WHERE conversation_id = $1 AND name = 'prepare_booking'", call.conversation_id
        )
    assert args["passengers"] == "[redacted]" and args["email"] == "[redacted]"
    assert "Kumar" not in json.dumps(args)


# --- the call record ---


async def test_close_writes_the_call_record(gateway, pool):
    call = await gateway.start_conversation("skyline", "browser", caller_masked="Browser caller")
    call.heard_agent("Hi, I'm Test, your travel assistant.")
    call.heard_caller("Hi, I'd like to book a flight from New York to Paris. My number is 98765 43210.")
    call.agent_started_speaking(0.82)
    _, held = await held_booking(call, passengers=(("Ravi", "Kumar"),))
    call.heard_agent("One seat on SK101, 53,000 rupees. Shall I book it?")
    call.caller_interrupted()
    call.heard_caller("Yes, go ahead.")
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    await call.close()
    async with tenant_tx(pool, "skyline") as conn:
        row = await conn.fetchrow("SELECT * FROM conversations WHERE conversation_id = $1", call.conversation_id)
        turns = await conn.fetch(
            "SELECT * FROM call_turns WHERE conversation_id = $1 ORDER BY seq", call.conversation_id
        )
    assert (row["intent"], row["outcome"], row["direction"]) == ("new_booking", "booked", "browser")
    assert row["booking_reference"] == done["booking"]["reference"] and row["customer_id"] is not None
    assert row["ended_at"] is not None and row["barge_ins"] == 1 and row["summary"].startswith("Booked ")
    assert [t["role"] for t in turns] == ["agent", "caller", "agent", "caller"]
    assert "98765" not in turns[1]["text"] and "[redacted]" in turns[1]["text"]


async def test_failed_and_abandoned_calls(gateway, pool):
    failed = await gateway.start_conversation("skyline", "inbound")
    await failed.close(failed=True)
    silent = await gateway.start_conversation("skyline", "inbound")
    await silent.close()
    await silent.close()  # a second close is a no-op
    async with tenant_tx(pool, "skyline") as conn:
        rows = await conn.fetch(
            "SELECT conversation_id, outcome FROM conversations WHERE conversation_id = ANY($1)",
            [failed.conversation_id, silent.conversation_id],
        )
    assert {r["conversation_id"]: r["outcome"] for r in rows} == {
        failed.conversation_id: "failed",
        silent.conversation_id: "abandoned",
    }


# --- tenant lookup by dialled number ---


async def test_dialled_number_resolves_to_its_tenant_only(pool, backend):
    assert await resolve_tenant(pool, " +15708322674 ") == "platform"
    assert await resolve_tenant(pool, "+15550100000") is None  # the platform's old placeholder number is gone
    assert await resolve_tenant(pool, "+19999999999") is None
    async with tenant_tx(pool, "platform") as conn:  # application queries still see one tenant's numbers
        assert await conn.fetchval("SELECT array_agg(e164) FROM tenant_numbers") == ["+15708322674"]
    async with tenant_tx(pool, "skyline") as conn:
        assert await conn.fetchval("SELECT count(*) FROM tenant_numbers") == 0


# --- demo history ---
