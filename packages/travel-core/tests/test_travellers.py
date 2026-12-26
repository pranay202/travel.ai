"""Traveller accounts (web sign-in) and the booking confirmation email, from the web page and from a phone call."""

import json
import re
from uuid import uuid4

import asyncpg
import pytest

from travel_core import travellers as t
from travel_core.db import tenant_tx
from travel_core.delivery import store
from travel_core.delivery.courier import Courier

P = "platform"
EMAIL = "asha.rao@example.com"


async def use(call, tool, **args):
    return await call.call(tool, json.dumps(args))


async def rows(pool, sql, *args):
    async with tenant_tx(pool, P) as conn:
        return [dict(r) for r in await conn.fetch(sql, *args)]


@pytest.fixture(autouse=True)
async def no_accounts(pool, backend):
    """The seed keeps accounts on purpose, so tests clear them."""
    async with t._auth_tx(pool, P) as conn:
        await conn.execute("DELETE FROM traveller_accounts")
        await conn.execute("DELETE FROM traveller_login_codes")


async def sign_in(pool, email=EMAIL, name=("Asha", "Rao")):
    challenge, code = await t.request_code(pool, P, email)
    token = await t.verify_code(pool, P, challenge, code)
    account = await t.session_account(pool, P, token)
    if account.needs_name and name:
        await t.set_name(pool, P, account, *name)
        account = await t.session_account(pool, P, token)
    return token, account


async def book(call, email=None, name=("Asha", "Rao")):
    """A one-flight trip, with a clear yes. Returns the commit result."""
    found = await use(call, "search_flights", origin="New York", destination="Paris")
    args = {"flights": [{"flight_id": found["flights"][0]["flight_id"]}],
            "travellers": [{"first_name": name[0], "last_name": name[1]}]}  # fmt: skip
    held = await use(call, "prepare_trip", **args, **({"email": email} if email else {}))
    call.heard_agent("Shall I book it?")
    call.heard_caller("Yes please.")
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    assert done["done"], done
    return done


async def confirm_email(call, pool, email):
    held = await use(call, "save_contact", email=email)
    assert "confirmation_id" in held, held
    call.heard_agent("Is that right?")
    call.heard_caller("Yes.")
    await use(call, "commit_contact", confirmation_id=held["confirmation_id"])
    (m, *_) = await rows(
        pool, "SELECT body FROM traveller_messages WHERE kind = 'verify_code' ORDER BY created_at DESC"
    )
    return await use(call, "confirm_contact_code", code=re.search(r"code is: (\w{6})", m["body"]).group(1))


async def trip_mail(pool, reference):
    return await rows(pool, """SELECT m.kind, m.subject, m.body, t.address FROM traveller_messages m
                               JOIN traveller_contacts t USING (contact_id) WHERE m.reference = $1
                               ORDER BY m.created_at""", reference)  # fmt: skip


# --- signing in ---


async def test_a_new_traveller_gives_a_name_once_and_gets_a_verified_contact(pool):
    _, account = await sign_in(pool, name=None)
    assert account.needs_name and await t.trips(pool, P, account) == []
    _, account = await sign_in(pool)
    assert account.name == "Asha Rao" and len(account.customer_ids) == 1
    _, again = await sign_in(pool, name=None)
    assert again == account
    (contact,) = await rows(pool, "SELECT * FROM traveller_contacts WHERE address = $1", EMAIL)
    assert contact["status"] == "verified" and str(contact["customer_id"]) == account.customer_ids[0]


async def test_codes_are_single_use_and_run_out_of_tries(pool):
    challenge, code = await t.request_code(pool, P, EMAIL)
    await t.verify_code(pool, P, challenge, f"{code[:3]} {code[3:].lower()}")  # as people type it
    with pytest.raises(t.CodeRefused, match="expired"):
        await t.verify_code(pool, P, challenge, code)

    challenge, code = await t.request_code(pool, P, EMAIL)
    reasons = []
    for _ in range(t.MAX_CODE_ATTEMPTS):
        with pytest.raises(t.CodeRefused) as refused:
            await t.verify_code(pool, P, challenge, "ZZZZZZ")
        reasons.append(refused.value.reason)
    assert reasons == ["wrong"] * (t.MAX_CODE_ATTEMPTS - 1) + ["expired"]
    with pytest.raises(t.CodeRefused, match="expired"):
        await t.verify_code(pool, P, challenge, code)
    with pytest.raises(t.CodeRefused, match="expired"):
        await t.verify_code(pool, P, str(uuid4()), code)


async def test_an_old_code_is_refused_and_one_address_gets_few_codes(pool):
    challenge, code = await t.request_code(pool, P, EMAIL)
    async with t._auth_tx(pool, P) as conn:
        await conn.execute("UPDATE traveller_login_codes SET expires_at = now()")
    with pytest.raises(t.CodeRefused, match="expired"):
        await t.verify_code(pool, P, challenge, code)
    for _ in range(t.MAX_CODES_PER_HOUR - 1):
        await t.request_code(pool, P, EMAIL)
    with pytest.raises(t.TooManyCodes):
        await t.request_code(pool, P, EMAIL)
    await t.request_code(pool, P, "someone.else@example.com")


async def test_sessions_end_and_unknown_tokens_are_nobody(pool):
    token, account = await sign_in(pool)
    assert (
        account and await t.session_account(pool, P, "guess") is None and await t.session_account(pool, P, None) is None
    )
    assert await t.session_account(pool, "skyline", token) is None
    await t.revoke(pool, P, token)
    assert await t.session_account(pool, P, token) is None
    token, _ = await sign_in(pool)
    async with t._auth_tx(pool, P) as conn:
        await conn.execute("UPDATE traveller_sessions SET expires_at = now()")
    assert await t.session_account(pool, P, token) is None


async def test_the_agents_role_cannot_reach_codes_or_sessions(pool):
    for table in ("traveller_login_codes", "traveller_sessions"):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await rows(pool, f"SELECT * FROM {table}")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await rows(pool, "DELETE FROM traveller_accounts RETURNING 1")
    await sign_in(pool)
    async with tenant_tx(pool, "skyline") as conn:
        assert await conn.fetchval("SELECT count(*) FROM traveller_accounts") == 0
    async with t._auth_tx(pool, P) as conn:
        dump = str([dict(r) for r in await conn.fetch("SELECT * FROM traveller_sessions")])
    assert "token_hash" in dump


async def test_a_demo_reset_keeps_the_account_and_makes_its_customer_again(pool, backend):
    token, before = await sign_in(pool)
    await backend.seed()
    after = await t.session_account(pool, P, token)
    assert after.name == "Asha Rao" and after.customer_ids and after.customer_ids != before.customer_ids


# --- booking on the web ---


async def test_a_web_booking_belongs_to_the_account_and_is_emailed_at_once(gateway, pool):
    _, account = await sign_in(pool)
    call = await gateway.start_conversation(P, "browser", customer_ids=account.customer_ids)
    (live,) = await rows(pool, "SELECT customer_id FROM conversations WHERE conversation_id = $1", call.conversation_id)
    assert str(live["customer_id"]) == account.customer_ids[0]  # the admin sees who it is from the start
    done = await book(call, name=("Ravi", "Rao"))  # booking for someone else still belongs to the account
    ref = done["trip"]["reference"]
    assert done["confirmation_email"] == "sent"
    (mail,) = await trip_mail(pool, ref)  # queued before the conversation ends
    assert mail["address"] == EMAIL and mail["kind"] == "booking_confirmation"
    assert ref in mail["subject"] and f"Booking reference: {ref}" in mail["body"]
    await call.close()
    assert len(await trip_mail(pool, ref)) == 1  # hanging up does not send the same details again
    assert await rows(pool, "SELECT 1 FROM traveller_messages WHERE kind = 'call_transcript'") == []
    assert [x.reference for x in await t.trips(pool, P, account)] == [ref]


async def test_signed_in_travellers_open_their_own_trips_only(gateway, pool):
    _, account = await sign_in(pool)
    call = await gateway.start_conversation(P, "browser", customer_ids=account.customer_ids)
    ref = (await book(call, name=("Ravi", "Rao")))["trip"]["reference"]
    await call.close()
    call = await gateway.start_conversation(P, "browser", customer_ids=account.customer_ids)
    assert (await use(call, "find_booking", reference=ref, first_name="Asha", last_name="Rao"))["verified"]
    refused = await use(call, "find_booking", reference="HSV3C9", first_name="Asha", last_name="Rao")
    assert refused["error"] == "not_verified"
    await call.close()


async def test_changing_someone_elses_trip_tells_its_owner_and_not_the_account(gateway, pool):
    phone = await gateway.start_conversation(P, "inbound")
    ref = (await book(phone, name=("Kabir", "Sen")))["trip"]["reference"]
    assert (await confirm_email(phone, pool, "kabir.sen@example.com"))["confirmed"]
    await phone.close()

    _, account = await sign_in(pool)
    web = await gateway.start_conversation(P, "browser", customer_ids=account.customer_ids)
    assert (await use(web, "find_booking", reference=ref, first_name="Kabir", last_name="Sen"))["verified"]
    held = await use(web, "prepare_cancellation")
    web.heard_agent("Shall I cancel it?")
    web.heard_caller("Yes.")
    assert (await use(web, "cancel_booking", confirmation_id=held["confirmation_id"]))["done"]
    await web.close()
    mails = await trip_mail(pool, ref)
    assert [m["kind"] for m in mails] == ["booking_confirmation", "trip_summary"]
    assert {m["address"] for m in mails} == {"kabir.sen@example.com"}
    assert await t.trips(pool, P, account) == []
    (record,) = await rows(
        pool, "SELECT customer_id FROM conversations WHERE conversation_id = $1", web.conversation_id
    )
    assert str(record["customer_id"]) == account.customer_ids[0]


# --- booking on the phone ---


async def test_a_phone_booking_is_emailed_once_the_code_is_read_back(call, pool):
    done = await book(call, email="ravi@example.com", name=("Ravi", "Iyer"))
    ref = done["trip"]["reference"]
    assert done["confirmation_email"] == "no_confirmed_email" and "save_contact" in done["instruction"]
    assert (await use(call, "send_trip_email"))["error"] == "no_confirmed_email"
    assert await trip_mail(pool, ref) == []  # nothing about the trip goes to an address nobody has proven
    assert (await confirm_email(call, pool, "ravi@example.com"))["confirmed"]
    (mail,) = await trip_mail(pool, ref)
    assert mail["kind"] == "booking_confirmation" and mail["address"] == "ravi@example.com"
    second = await book(call, name=("Ravi", "Iyer"))
    assert second["confirmation_email"] == "sent"


async def test_the_reference_can_be_sent_again_but_not_in_a_loop(call, pool):
    ref = (await book(call, name=("Ravi", "Iyer")))["trip"]["reference"]
    assert (await use(call, "send_trip_email"))["error"] == "no_confirmed_email"
    await confirm_email(call, pool, "ravi@example.com")
    assert [(await use(call, "send_trip_email"))["sent"] for _ in range(3)] == [True] * 3
    assert len(await trip_mail(pool, ref)) == 2


async def test_send_trip_email_needs_a_verified_trip(call):
    assert (await use(call, "send_trip_email"))["error"] == "not_verified"


async def test_phone_trips_join_the_account_only_when_the_inbox_was_proven_there(gateway, pool):
    refs = {}
    for name, email, proven in ((("Asha", "Rao"), EMAIL, False), (("Mira", "Das"), "mira@example.com", True)):
        phone = await gateway.start_conversation(P, "inbound")
        refs[email] = (await book(phone, email=email, name=name))["trip"]["reference"]
        if proven:
            assert (await confirm_email(phone, pool, email))["confirmed"]
        await phone.close()
    _, mira = await sign_in(pool, "mira@example.com", name=None)
    assert mira.name == "Mira Das"  # known from the call, so she is not asked again
    assert [x.reference for x in await t.trips(pool, P, mira)] == [refs["mira@example.com"]]
    _, asha = await sign_in(pool)
    assert await t.trips(pool, P, asha) == []  # an address only spoken on a call proves nothing


async def test_a_later_contact_on_someones_record_does_not_open_their_trips(call, gateway, pool):
    await book(call, name=("Kabir", "Sen"))
    await confirm_email(call, pool, "kabir.sen@example.com")
    await confirm_email(call, pool, "mallory@example.com")
    _, mallory = await sign_in(pool, "mallory@example.com", name=("Mal", "Lory"))
    assert await t.trips(pool, P, mallory) == []
    _, kabir = await sign_in(pool, "kabir.sen@example.com", name=None)
    assert len(await t.trips(pool, P, kabir)) == 1


async def test_a_phone_caller_cannot_add_contacts_to_an_account(gateway, pool):
    await sign_in(pool)
    phone = await gateway.start_conversation(P, "inbound")
    done = await book(phone, email=EMAIL, name=("Mal", "Lory"))  # says the account holder's address
    assert done["confirmation_email"] == "sent"  # to the account holder, who sees the booking
    assert (await use(phone, "save_contact", email="mallory@example.com"))["error"] == "account_holder"
    await phone.close()


# --- sending ---


async def test_an_email_only_courier_leaves_telegram_to_the_other_one(call, pool):
    await book(call, name=("Ravi", "Iyer"))
    await confirm_email(call, pool, "ravi@example.com")
    async with tenant_tx(pool, P) as conn:
        customer = await conn.fetchval("SELECT customer_id FROM traveller_contacts")
        chat = await conn.fetchval(
            """INSERT INTO traveller_contacts (tenant_id, customer_id, channel, address, status, verified_at,
                   telegram_chat_id) VALUES ('platform', $1, 'telegram', '+919876543210', 'verified', now(), 5)
               RETURNING contact_id""", customer)  # fmt: skip
        await store.enqueue(conn, P, chat, customer, "trip_summary", "tg", "Your trip", "body")

    class Outbox:
        sent: list = []

        async def send(self, to, subject, body):
            self.sent.append(to)

    await Courier(pool, P, Outbox(), None, only="email").send_due()
    assert set(Outbox.sent) == {"ravi@example.com"}
    (left,) = await rows(pool, "SELECT status, attempts FROM traveller_messages WHERE dedupe_key = 'tg'")
    assert left == {"status": "queued", "attempts": 0}
