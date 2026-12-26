import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest

from travel_core.db import tenant_tx
from travel_core.tools import gateway as gw
from travel_core.tools.gateway import ToolGateway
from travel_core.travel.backend import TravelError

# Direct Skyline sales (test-only agent and bookings, travel_core.testing.skyline_direct).
pytestmark = pytest.mark.usefixtures("skyline_direct")


@pytest.fixture
def call(skyline_call):
    """These tests exercise the gateway on Skyline selling its own flights directly (flight-only)."""
    return skyline_call


def fid(number, day):
    """The seeded flight id for a schedule number on seed day `day` (seed.json counts days from today, UTC)."""
    return f"{number}-{datetime.now(UTC).date() + timedelta(days=day):%m%d}"


# QTX7M9 (Daniel and Leela D'Souza, Standard) flies SK201 on day 6; its first rebooking option is SK203 that day.
BOOKED, CHOSEN = fid("SK201", 6), fid("SK203", 6)


async def use(call, tool, **args):
    return await call.call(tool, json.dumps(args))


async def verify(call, reference="QTX7M9", first_name="Daniel", last_name="D'Souza"):
    result = await use(call, "find_booking", reference=reference, first_name=first_name, last_name=last_name)
    assert result["verified"]


def agree(call, words="Yes, go ahead."):
    call.heard_agent("So that's the change and the cost. Shall I go ahead?")
    call.heard_caller(words)


async def seats(pool, flight_id):
    async with tenant_tx(pool, "skyline") as conn:
        return await conn.fetchval("SELECT seats_left FROM travel_flights WHERE flight_id = $1", flight_id)


async def option(call, index=0):
    return (await use(call, "search_rebooking_options"))["options"][index]


# --- verification ---


async def test_nothing_about_a_booking_before_verification(call):
    for tool in ("search_rebooking_options", "get_fare_rules", "get_flight_status", "prepare_cancellation"):
        assert (await use(call, tool))["error"] == "not_verified"
    assert (await use(call, "prepare_change", flight_id="SK705-0101"))["error"] == "not_verified"


async def test_spoken_reference_verifies(call):
    result = await use(
        call, "find_booking", reference="quebec tango x-ray seven mike nine", first_name="daniel", last_name="dsouza"
    )
    assert result["booking"]["reference"] == "QTX7M9"


async def test_failed_verification_gives_nothing_away_and_locks(call):
    wrong_name = await use(call, "find_booking", reference="QTX7M9", first_name="Ann", last_name="Smith")
    assert wrong_name["error"] == "not_verified"
    assert "Souza" not in json.dumps(wrong_name)
    assert (await use(call, "find_booking", reference="ZZZZZZ", first_name="Ann", last_name="Smith"))[
        "error"
    ] == "verification_locked"
    right = await use(call, "find_booking", reference="QTX7M9", first_name="Daniel", last_name="D'Souza")
    assert right["error"] == "verification_locked"


async def test_a_name_with_no_letters_never_matches(call):
    assert (await use(call, "find_booking", reference="QTX7M9", first_name="Daniel", last_name="..."))[
        "error"
    ] == "not_verified"


async def test_another_tenants_booking_is_invisible(call):
    # A platform trip reference lives only in the platform's rows, so a Skyline call cannot find it.
    assert (await use(call, "find_booking", reference="HTR4F7", first_name="Meera", last_name="Pillai"))[
        "error"
    ] == "not_verified"


# --- change with fees ---


async def test_change_costs_come_from_the_fare_rules(call, pool):
    await verify(call)
    chosen = await option(call)
    assert (chosen["flight_number"], chosen["flight_id"]) == ("SK203", CHOSEN)
    # Two passengers: 4,000 fee each plus 1,400 fare difference each (11,200 - 9,800 paid).
    assert chosen["cost_to_change"] == "10,800 INR"
    held = await use(call, "prepare_change", flight_id=chosen["flight_id"])
    assert (held["change_fee"], held["fare_difference"], held["total_to_pay"]) == (
        "8,000 INR",
        "2,800 INR",
        "10,800 INR",
    )
    assert await seats(pool, CHOSEN) == 5

    agree(call)
    done = await use(call, "commit_change", confirmation_id=held["confirmation_id"])
    assert done["done"] and done["charged"] == "10,800 INR"
    assert done["booking"]["flight"]["flight_number"] == "SK203"
    assert (await seats(pool, CHOSEN), await seats(pool, BOOKED)) == (3, 11)


async def test_basic_fare_cannot_change_unless_the_airline_cancelled(call, backend):
    await verify(call, "BRV4K2", "Ananya", "Sharma")
    assert (await use(call, "search_rebooking_options"))["error"] == "not_changeable"

    booking = await backend.get_booking("skyline", "BRV4K2")
    # The platform trip BRV4K2 holds a leg on the same flight (SRV4KA), so both bookings are affected.
    assert "BRV4K2" in await backend.cancel_flight("skyline", booking.flight.flight_id, "crew availability")
    options = (await use(call, "search_rebooking_options"))["options"]
    # Closest to the 09:00 departure: SK103 that evening, then SK105 the evening before.
    assert [o["flight_number"] for o in options] == ["SK103", "SK105"]
    assert {o["cost_to_change"] for o in options} == {"0 INR"}
    held = await use(call, "prepare_change", flight_id=options[1]["flight_id"])
    agree(call)
    done = await use(call, "commit_change", confirmation_id=held["confirmation_id"])
    assert done["charged"] == "0 INR"


async def test_cancellation_refund(call):
    await verify(call)
    held = await use(call, "prepare_cancellation")
    # Two passengers paid 9,800 each on Standard; the fee is 7,000 each.
    assert (held["cancellation_fee"], held["refund"]) == ("14,000 INR", "5,600 INR")
    agree(call, "Yes, cancel it please")
    done = await use(call, "cancel_booking", confirmation_id=held["confirmation_id"])
    assert done["booking"]["status"] == "cancelled"
    assert (await use(call, "prepare_cancellation"))["error"] == "booking_cancelled"


# --- confirmation guard ---


async def prepared(call):
    await verify(call)
    return (await use(call, "prepare_change", flight_id=(await option(call))["flight_id"]))["confirmation_id"]


async def refused(call, pool, confirmation_id):
    result = await use(call, "commit_change", confirmation_id=confirmation_id)
    assert "done" not in result
    assert await seats(pool, CHOSEN) == 5
    return result["error"]


async def test_no_commit_without_a_read_back(call, pool):
    cid = await prepared(call)
    # The words that asked for the change arrive late. They are not agreement to the price.
    call.heard_caller("Yes, the afternoon one please")
    assert await refused(call, pool, cid) == "not_confirmed"


async def test_no_commit_when_the_caller_stays_silent(call, pool, monkeypatch):
    monkeypatch.setattr(gw, "CALLER_TURN_WAIT_S", 0.05)
    cid = await prepared(call)
    call.heard_agent("That's 6,000 rupees. Shall I go ahead?")
    assert await refused(call, pool, cid) == "not_confirmed"


async def test_a_change_of_mind_wins(call, pool):
    cid = await prepared(call)
    agree(call, "Yes.")
    call.heard_caller("Wait, no.")
    assert await refused(call, pool, cid) == "not_confirmed"


async def test_a_yes_that_arrives_just_after_the_function_call_counts(call):
    cid = await prepared(call)
    call.heard_agent("Shall I go ahead?")
    commit = asyncio.create_task(use(call, "commit_change", confirmation_id=cid))
    await asyncio.sleep(0.05)
    call.heard_caller("Yes")
    assert (await commit)["done"]


async def test_only_the_latest_quote_can_be_committed(call, pool):
    old = await prepared(call)
    await use(call, "prepare_cancellation")
    agree(call)
    assert await refused(call, pool, old) == "confirmation_expired"


async def test_a_cancel_id_cannot_commit_a_change(call, pool):
    await verify(call)
    held = await use(call, "prepare_cancellation")
    agree(call)
    assert await refused(call, pool, held["confirmation_id"]) == "unknown_confirmation"


async def test_a_confirmation_from_another_call_is_unknown(call, gateway, pool):
    cid = await prepared(call)
    other = await gateway.start_conversation("skyline", "inbound")
    await verify(other)
    agree(other)
    assert await refused(other, pool, cid) == "unknown_confirmation"
    await other.close()


async def test_expired_quote(call, pool):
    cid = await prepared(call)
    agree(call)
    async with tenant_tx(pool, "skyline") as conn:
        await conn.execute("UPDATE pending_confirmations SET expires_at = now() WHERE confirmation_id = $1", cid)
    assert await refused(call, pool, cid) == "confirmation_expired"


async def test_price_change_after_the_read_back_blocks_the_commit(call, pool):
    cid = await prepared(call)
    agree(call)
    async with tenant_tx(pool, "skyline") as conn:
        await conn.execute("UPDATE travel_flights SET fare = fare + 100 WHERE flight_number = 'SK203'")
    assert await refused(call, pool, cid) == "quote_changed"


# --- idempotency and races ---


async def test_repeated_and_concurrent_commits_write_once(call, pool):
    cid = await prepared(call)
    agree(call)
    results = await asyncio.gather(*(use(call, "commit_change", confirmation_id=cid) for _ in range(4)))
    results.append(await use(call, "commit_change", confirmation_id=cid))
    assert all(r == results[0] and r["done"] for r in results)
    assert await seats(pool, CHOSEN) == 3


async def test_two_calls_cannot_oversell_the_last_seats(gateway, pool):
    async with tenant_tx(pool, "skyline") as conn:
        await conn.execute("UPDATE travel_flights SET seats_left = 2 WHERE flight_id = $1", CHOSEN)
        await conn.execute(
            """INSERT INTO travel_bookings (tenant_id, reference, flight_id, fare_class, fare_paid)
               SELECT tenant_id, 'SECOND', flight_id, fare_class, fare_paid
               FROM travel_bookings WHERE reference = 'QTX7M9'"""
        )
        await conn.execute("INSERT INTO travel_passengers VALUES ('skyline', 'SECOND', 0, 'Omar', 'Khan')")
    ids = []
    calls = [await gateway.start_conversation("skyline", "inbound") for _ in range(2)]
    for conversation, who in zip(calls, [("QTX7M9", "Daniel", "D'Souza"), ("SECOND", "Omar", "Khan")], strict=True):
        await verify(conversation, *who)
        held = await use(conversation, "prepare_change", flight_id=(await option(conversation))["flight_id"])
        agree(conversation)
        ids.append(held["confirmation_id"])
    results = await asyncio.gather(
        *(use(c, "commit_change", confirmation_id=i) for c, i in zip(calls, ids, strict=True))
    )
    assert sorted(r.get("error", "done") for r in results) == ["done", "flight_unavailable"]
    assert await seats(pool, CHOSEN) >= 0
    for conversation in calls:
        await conversation.close()


# --- everything else ---


async def test_policy_lookup(call):
    result = await use(call, "lookup_policy", question="um can I bring my dog on the plane with me")
    assert result["policies"][0]["topic"] == "Pets"
    assert (await use(call, "lookup_policy", question="cryptocurrency"))["policies"] == []


async def test_flight_status_by_spoken_number(call):
    assert (await use(call, "get_flight_status", flight_number="S K 1 0 1"))["flight"]["status"] == "scheduled"
    assert (await use(call, "get_flight_status", flight_number="SK999"))["error"] == "flight_not_found"


async def test_handoff_is_redacted_and_stored(gateway, pool):
    received = []

    async def transfer(handoff):
        received.append(handoff)

    call = await gateway.start_conversation("skyline", "inbound", transfer)
    summary = "Caller read out card 4242 4242 4242 4242 and wants a refund."
    assert (await use(call, "request_human", reason="refund", summary=summary))["transferring"]
    assert "4242" not in received[0].summary
    async with tenant_tx(pool, "skyline") as conn:
        row = await conn.fetchrow("SELECT * FROM conversations WHERE conversation_id = $1", call.conversation_id)
    assert row["outcome"] == "transferred" and "4242" not in row["handoff_summary"]
    await call.close()


async def test_handoff_without_anyone_to_take_it(call):
    assert (await use(call, "request_human", reason="x", summary="y"))["error"] == "no_human_available"


async def test_bad_calls_from_the_model_are_explained_not_raised(call):
    assert (await call.call("drop_tables", "{}"))["error"] == "unknown_tool"
    assert (await call.call("find_booking", "{not json"))["error"] == "invalid_arguments"
    assert (await use(call, "find_booking", reference="QTX7M9"))["error"] == "invalid_arguments"


async def test_backend_failure_retries_once_then_offers_a_person(pool, backend):
    class Broken:
        async def get_booking(self, *_):
            raise ConnectionError("secret-host:5432 refused")

    call = await ToolGateway(pool, Broken()).start_conversation("skyline", "inbound")
    first = await use(call, "find_booking", reference="QTX7M9", first_name="x", last_name="x")
    second = await use(call, "find_booking", reference="QTX7M9", first_name="x", last_name="x")
    assert "try again" in first["instruction"] and "person" in second["instruction"]
    assert "secret-host" not in json.dumps([first, second])
    await call.close()


async def test_slow_backend_times_out(pool, backend, monkeypatch):
    class Slow:
        async def get_booking(self, *_):
            await asyncio.sleep(30)

    monkeypatch.setattr(gw, "TOOL_TIMEOUT_S", 0.05)
    call = await ToolGateway(pool, Slow()).start_conversation("skyline", "inbound")
    assert (await use(call, "find_booking", reference="QTX7M9", first_name="x", last_name="x"))[
        "error"
    ] == "tool_failed"
    await call.close()


async def test_audit_rows_hold_no_caller_details(call, pool):
    await verify(call)
    await call.close()
    async with tenant_tx(pool, "skyline") as conn:
        row = await conn.fetchrow("SELECT * FROM tool_calls WHERE conversation_id = $1", call.conversation_id)
    assert (row["name"], row["status"]) == ("find_booking", "ok")
    assert row["args"] == {"reference": "[redacted]", "first_name": "[redacted]", "last_name": "[redacted]"}


# --- tenant isolation ---


async def test_row_level_security_covers_every_tenant_table(pool, backend):
    async with pool.acquire() as conn:
        unprotected = await conn.fetch(
            """SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
               WHERE a.attname = 'tenant_id' AND c.relkind = 'r' AND NOT (c.relrowsecurity AND c.relforcerowsecurity)"""
        )
    assert unprotected == []
    async with tenant_tx(pool, "platform") as conn:
        # The platform sells trips; the flight legs it sold live in Skyline's rows, not here.
        assert await conn.fetchval("SELECT count(*) FROM travel_trips") == 15  # seed.json trips
        assert await conn.fetchval("SELECT count(*) FROM travel_bookings") == 0
        assert await conn.fetchval("SELECT count(*) FROM travel_bookings WHERE tenant_id = 'skyline'") == 0
        assert await conn.execute("UPDATE travel_bookings SET fare_paid = 0 WHERE tenant_id = 'skyline'") == "UPDATE 0"


async def test_unknown_tenant(gateway):
    with pytest.raises(LookupError):
        await gateway.start_conversation("nobody", "inbound")


async def test_cancelling_an_unknown_flight(backend):
    with pytest.raises(TravelError):
        await backend.cancel_flight("skyline", "SK000-0101", "x")
