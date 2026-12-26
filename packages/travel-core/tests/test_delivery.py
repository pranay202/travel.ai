"""Traveller contacts and delivery (spec 2026-12-26 delivery §3, dangers 8-16).

On the call: save_contact -> read back -> clear yes -> commit_contact (code email only) -> confirm_contact_code (email
verified -> trip summary, Telegram link email). At hang-up: transcripts to contacts verified before the call ended.
The courier re-checks scope and the allowlist at send time; Telegram links work once. `call` is an inbound platform
call (Dora); HSV3C9 (Kabir Malhotra) and NVR6P3 (Priya Nair) are seeded platform trips of two different customers.
"""

import json
import logging
import re

import httpx
import pytest

from travel_core.db import tenant_tx
from travel_core.delivery import contacts as c
from travel_core.delivery import courier as courier_mod
from travel_core.delivery import store
from travel_core.tools import definitions as d
from travel_core.tools.gateway import _redact_args
from travel_core.tools.text import redact
from travel_core.travel.backend import TravelError

KABIR = {"reference": "HSV3C9", "first_name": "Kabir", "last_name": "Malhotra"}
PRIYA = {"reference": "NVR6P3", "first_name": "Priya", "last_name": "Nair"}
EMAIL = "kabir.m@example.com"
PHONE = "+919876543210"
BOT = "dora_test_bot"
TOKEN = "123456:SECRET-bot-token"


async def use(call, tool, **args):
    return await call.call(tool, json.dumps(args, default=str))


def agree(call):
    call.heard_agent("That's k a b i r dot m at example dot com. Is that right?")
    call.heard_caller("Yes, that's right.")


async def platform(pool, sql, *args):
    async with tenant_tx(pool, "platform") as conn:
        return [dict(r) for r in await conn.fetch(sql, *args)]


async def messages(pool, kind=None):
    rows = await platform(pool, "SELECT m.*, t.address FROM traveller_messages m JOIN traveller_contacts t "
                                "USING (tenant_id, contact_id) ORDER BY m.created_at")  # fmt: skip
    return [r for r in rows if kind is None or r["kind"] == kind]


async def save(call, email=EMAIL, phone=None, yes=True):
    args = {k: v for k, v in (("email", email), ("telegram_phone", phone)) if v}
    held = await use(call, "save_contact", **args)
    assert "confirmation_id" in held, held
    if yes:
        agree(call)
    return await use(call, "commit_contact", confirmation_id=held["confirmation_id"])


async def latest_code(pool, address=EMAIL) -> str:
    rows = [m for m in await messages(pool, "verify_code") if m["address"] == address]
    return re.search(r"Your code is: (\w{6})", rows[-1]["body"]).group(1)


async def confirmed(call, pool, who=KABIR, email=EMAIL, phone=None):
    """Verify the caller, save and confirm a contact. Returns the customer id."""
    assert (await use(call, "find_booking", **who))["verified"]
    assert (await save(call, email, phone))["done"]
    done = await use(call, "confirm_contact_code", code=await latest_code(pool, email))
    assert done.get("confirmed"), done
    (row,) = await platform(pool, "SELECT customer_id FROM traveller_contacts WHERE address = $1", email)
    return row["customer_id"]


@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", BOT)


# --- normalising what the model heard ---


@pytest.mark.parametrize("raw", ["a@b.com\r\nBcc: x@y.com", "a@b.com\nx", "john smith@gmail.com", "a..b@gmail.com",
                                 "john@localhost", "john.gmail.com", "x" * 250 + "@example.com", ""])  # fmt: skip
def test_bad_emails_refused(raw):
    with pytest.raises(TravelError):
        c.normalize_email(raw)


def test_email_is_lowered():
    assert c.normalize_email("  John.Smith@Gmail.COM ") == "john.smith@gmail.com"


@pytest.mark.parametrize("raw", ["98765 43210", "9876543210", "+0 98765 43210", "+91 98", "call me"])
def test_phone_needs_a_country_code(raw):
    with pytest.raises(TravelError):
        c.normalize_phone(raw)


@pytest.mark.parametrize("raw", ["+91 98765 43210", "0091 98765-43210", "+91 (98765) 43210"])
def test_phone_is_e164(raw):
    assert c.normalize_phone(raw) == PHONE


@pytest.mark.parametrize("said", ["it's john dot smith at gmail dot com", "k a b i r at example dot in",
                                  "mail me at priya underscore n at outlook dot co dot uk"])  # fmt: skip
def test_spoken_emails_redacted(said):
    out = redact(said)
    assert "[redacted]" in out and "gmail" not in out and "example" not in out and "outlook" not in out


@pytest.mark.parametrize("said", ["the flight lands at nine dot thirty", "meet at gate four dot two", "at Rome"])
def test_ordinary_speech_not_redacted(said):
    assert redact(said) == said


def test_codes_avoid_lookalike_characters():
    codes = {c.new_code() for _ in range(200)}
    assert all(len(x) == 6 and not set(x) & set("0O1I") for x in codes)
    assert c.code_hash("a", "ABC234") != c.code_hash("b", "ABC234")  # bound to the contact


# --- on the call: verification and consent ---


async def test_save_needs_a_verified_caller(call, pool):
    out = await use(call, "save_contact", email=EMAIL)
    assert out["error"] == "not_verified"
    assert await platform(pool, "SELECT * FROM traveller_contacts") == []


async def test_commit_needs_a_clear_yes(call, pool):
    await use(call, "find_booking", **KABIR)
    held = await use(call, "save_contact", email=EMAIL)
    assert held["email_spelled"] == "k a b i r dot m at e x a m p l e dot c o m"
    call.heard_agent("Is that right?")
    call.heard_caller("hmm, maybe")
    out = await use(call, "commit_contact", confirmation_id=held["confirmation_id"])
    assert out["error"] == "not_confirmed"
    assert await platform(pool, "SELECT * FROM traveller_contacts") == []


async def test_switching_trips_between_readback_and_yes_saves_nothing(call, pool):
    await use(call, "find_booking", **KABIR)
    held = await use(call, "save_contact", email=EMAIL)
    assert (await use(call, "find_booking", **PRIYA))["verified"]
    agree(call)
    out = await use(call, "commit_contact", confirmation_id=held["confirmation_id"])
    assert out["error"] == "confirmation_expired"
    assert await platform(pool, "SELECT * FROM traveller_contacts") == []


async def test_header_injection_refused_on_the_call(call, pool):
    await use(call, "find_booking", **KABIR)
    out = await use(call, "save_contact", email="kabir@example.com\r\nBcc: all@evil.example")
    assert out["error"] == "invalid_email"


async def test_contact_args_never_reach_the_audit_trail(call, pool):
    await use(call, "find_booking", **KABIR)
    await use(call, "save_contact", email=EMAIL, telegram_phone=PHONE)
    await use(call, "confirm_contact_code", code="ZZZZZZ")
    rows = await platform(pool, "SELECT name, args FROM tool_calls WHERE conversation_id = $1",
                          call.conversation_id)  # fmt: skip
    dump = json.dumps(rows, default=str)
    assert EMAIL not in dump and "9876543210" not in dump and "ZZZZZZ" not in dump
    assert _redact_args(d.SaveContact(email=EMAIL, telegram_phone=PHONE)) == {
        "email": "[redacted]", "telegram_phone": "[redacted]"}  # fmt: skip
    assert _redact_args(d.ContactCode(code="ABC234")) == {"code": "[redacted]"}


def test_contact_tools_are_offered_to_the_agent():
    assert {"save_contact", "commit_contact", "confirm_contact_code"} <= set(d.TOOLS)


# --- codes ---


async def test_first_email_is_only_a_code(call, pool):
    await use(call, "find_booking", **KABIR)
    done = await save(call)
    assert done["done"] and done["email"] == "code_sent"
    (only,) = await messages(pool)
    assert only["kind"] == "verify_code" and only["address"] == EMAIL
    assert "HSV3C9" not in only["body"] and "Kabir" not in only["body"] and "Malhotra" not in only["body"]
    (contact,) = await platform(pool, "SELECT * FROM traveller_contacts")
    assert contact["status"] == "pending" and await latest_code(pool) not in str(contact)


async def test_confirmed_code_sends_the_trip_and_the_telegram_link(call, pool, bot):
    await use(call, "find_booking", **KABIR)
    done = await save(call, EMAIL, PHONE)
    assert done["telegram"] == "waiting_for_email"  # no Telegram link before the email is confirmed
    assert [m["kind"] for m in await messages(pool)] == ["verify_code"]
    assert (await use(call, "confirm_contact_code", code=" ".join(await latest_code(pool))))["confirmed"]
    kinds = [m["kind"] for m in await messages(pool)]
    assert kinds.count("trip_summary") == 1 and kinds.count("telegram_link") == 1
    (summary,) = await messages(pool, "trip_summary")
    assert "HSV3C9" in summary["body"] and summary["address"] == EMAIL
    (link,) = await messages(pool, "telegram_link")
    assert f"https://t.me/{BOT}?start=" in link["body"] and link["address"] == EMAIL


async def test_five_wrong_codes_lock(call, pool):
    await use(call, "find_booking", **KABIR)
    await save(call)
    right = await latest_code(pool)
    for _ in range(store.MAX_CODE_ATTEMPTS):
        assert (await use(call, "confirm_contact_code", code="ZZZZZZ"))["error"] == "wrong_code"
    assert (await use(call, "confirm_contact_code", code=right))["error"] == "code_locked"


async def test_expired_code_refused(call, pool):
    await use(call, "find_booking", **KABIR)
    await save(call)
    await platform(pool, "UPDATE traveller_contacts SET code_expires_at = now() - interval '1 second' RETURNING 1")
    assert (await use(call, "confirm_contact_code", code=await latest_code(pool)))["error"] == "no_code"


async def test_a_code_only_confirms_its_own_customers_contact(call, gateway, pool):
    await use(call, "find_booking", **KABIR)
    await save(call)
    other = await gateway.start_conversation("platform", "inbound")
    try:
        assert (await use(other, "find_booking", **PRIYA))["verified"]
        assert (await use(other, "confirm_contact_code", code=await latest_code(pool)))["error"] == "no_code"
    finally:
        await other.close()
    (contact,) = await platform(pool, "SELECT status FROM traveller_contacts")
    assert contact["status"] == "pending"


async def test_at_most_three_code_emails_a_day(call, pool):
    await use(call, "find_booking", **KABIR)
    statuses = [(await save(call))["email"] for _ in range(store.MAX_CODES_PER_DAY + 1)]
    assert statuses == ["code_sent"] * store.MAX_CODES_PER_DAY + ["too_many_codes"]
    assert len(await messages(pool, "verify_code")) == store.MAX_CODES_PER_DAY


async def test_a_new_contact_is_announced_to_the_old_one(call, pool):
    await confirmed(call, pool)
    await save(call, "new.address@example.org")
    (notice,) = await messages(pool, "contact_added")
    assert notice["address"] == EMAIL
    assert "n•••@example.org" in notice["body"] and "new.address@example.org" not in notice["body"]


# --- after the call ---


async def test_transcripts_only_for_calls_after_confirmation(gateway, backend, pool):
    first = await gateway.start_conversation("platform", "inbound")
    await use(first, "find_booking", **KABIR)
    await save(first)  # code sent, not read yet
    first.heard_caller("What time is my flight?")
    await first.close()
    assert await messages(pool, "call_transcript") == []

    second = await gateway.start_conversation("platform", "inbound")
    await use(second, "find_booking", **KABIR)
    assert (await use(second, "confirm_contact_code", code=await latest_code(pool)))["confirmed"]
    second.heard_caller("Thanks, that's all.")
    await second.close()
    (sent,) = await messages(pool, "call_transcript")
    assert sent["address"] == EMAIL and "that's all" in sent["body"]
    async with tenant_tx(pool, "platform") as conn:  # the earlier call stays out, and a second close queues nothing
        assert await store.after_call(conn, "platform", first.conversation_id) == 0
        assert await store.after_call(conn, "platform", second.conversation_id) == 0
    assert len(await messages(pool, "call_transcript")) == 1


async def test_transcript_masks_the_spoken_address(call, pool):
    await use(call, "find_booking", **KABIR)
    call.heard_caller("my email is kabir dot m at example dot com")
    await save(call)
    await use(call, "confirm_contact_code", code=await latest_code(pool))
    await call.close()
    # The contact was confirmed during this call, so its transcript is not sent (only calls ending after it are)...
    # ...but the stored turns are already masked for when it is.
    rows = await platform(pool, "SELECT text FROM call_turns WHERE conversation_id = $1", call.conversation_id)
    assert rows and all("example" not in r["text"] for r in rows)


async def test_another_customers_trip_is_never_summarised(call, pool):
    customer = await confirmed(call, pool)
    (contact,) = await platform(pool, "SELECT contact_id FROM traveller_contacts WHERE address = $1", EMAIL)
    async with tenant_tx(pool, "platform") as conn:
        assert await store.enqueue_trip_summary(conn, "platform", contact["contact_id"], customer, "NVR6P3",
                                                "trip:test:other") == 0  # fmt: skip


# --- courier ---


class FakeEmail:
    def __init__(self, fail=False):
        self.sent: list[tuple[str, str, str]] = []
        self.fail = fail

    async def send(self, to, subject, body):
        if self.fail:
            raise ConnectionError("smtp down: to " + to)
        self.sent.append((to, subject, body))


def telegram(record: list, updates=()):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getUpdates"):
            return httpx.Response(200, json={"ok": True, "result": list(updates)})
        record.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {}})

    return courier_mod.TelegramApi(TOKEN, httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def start(chat_id, text, chat_type="private"):
    return {"update_id": 1, "message": {"chat": {"id": chat_id, "type": chat_type}, "text": text}}


async def test_courier_sends_once_and_scrubs_the_body(call, pool):
    await use(call, "find_booking", **KABIR)
    await save(call)
    email = FakeEmail()
    courier = courier_mod.Courier(pool, "platform", email, None)
    assert await courier.send_due() == 1 and await courier.send_due() == 0
    ((to, subject, body),) = email.sent
    assert to == EMAIL and "Your code is" in body
    (m,) = await messages(pool)
    assert m["status"] == "sent" and m["body"] == "[sent]"


async def test_allowlist_suppresses_other_addresses(call, pool):
    await use(call, "find_booking", **KABIR)
    await save(call)
    email = FakeEmail()
    allow = courier_mod.Allowlist.parse("owner@example.net, @trusted.example")
    assert allow.allows("Owner@Example.net") and allow.allows("x@trusted.example") and not allow.allows(EMAIL)
    await courier_mod.Courier(pool, "platform", email, None, allow).send_due()
    assert email.sent == []
    (m,) = await messages(pool)
    assert (m["status"], m["last_error"], m["body"]) == ("suppressed", "not_allowlisted", "[suppressed]")


async def test_revoked_contact_gets_nothing(call, pool):
    await confirmed(call, pool)
    await platform(pool, "UPDATE traveller_messages SET status = 'sent' WHERE kind = 'verify_code' RETURNING 1")
    await platform(pool, "UPDATE traveller_contacts SET status = 'revoked' RETURNING 1")
    email = FakeEmail()
    await courier_mod.Courier(pool, "platform", email, None).send_due()
    assert email.sent == []
    assert {m["status"] for m in await messages(pool, "trip_summary")} == {"suppressed"}


async def test_failures_back_off_then_give_up(call, pool, caplog):
    await use(call, "find_booking", **KABIR)
    await save(call)
    courier = courier_mod.Courier(pool, "platform", FakeEmail(fail=True), None)
    for attempt in range(1, store.MAX_SEND_ATTEMPTS + 1):
        await courier.send_due()
        (m,) = await messages(pool)
        assert m["attempts"] == attempt and m["last_error"] == "ConnectionError"
        await platform(pool, "UPDATE traveller_messages SET next_attempt_at = now() RETURNING 1")
    (m,) = await messages(pool)
    assert m["status"] == "failed" and m["body"] == "[failed]"
    assert EMAIL not in caplog.text  # errors are logged by type only


def test_smtp_headers_are_built_safely(monkeypatch):
    sent = []

    class FakeSmtp:
        def __init__(self, *a, **k): ...
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, *a): ...
        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(courier_mod.smtplib, "SMTP_SSL", FakeSmtp)
    smtp = courier_mod.SmtpSender("smtp.example", 465, "u", "p", "Dora <dora@example.com>")
    smtp._send(EMAIL, "Your trip", "body")
    (msg,) = sent
    assert msg["To"] == EMAIL and msg["From"] == "Dora <dora@example.com>" and msg["Bcc"] is None
    with pytest.raises(ValueError):  # a raw CR/LF never becomes a second header
        smtp._send("a@b.com\r\nBcc: all@evil.example", "x", "y")


async def test_telegram_link_works_once_and_the_token_stays_out_of_logs(call, pool, bot, caplog):
    caplog.set_level(logging.DEBUG)
    await use(call, "find_booking", **KABIR)
    await save(call, EMAIL, PHONE)
    await use(call, "confirm_contact_code", code=await latest_code(pool))
    (link,) = await messages(pool, "telegram_link")
    token = re.search(r"start=([\w-]+)", link["body"]).group(1)
    replies: list = []
    courier = courier_mod.Courier(pool, "platform", FakeEmail(), telegram(replies))

    await courier.handle_update(start(555, f"/start {token}"))
    await courier.handle_update(start(777, f"/start {token}"))  # replayed, from another chat
    assert [r["text"] for r in replies] == [courier_mod.LINKED, courier_mod.LINK_FAILED]
    (tg,) = await platform(pool, "SELECT * FROM traveller_contacts WHERE channel = 'telegram'")
    assert tg["status"] == "verified" and tg["telegram_chat_id"] == 555 and tg["link_hash"] is None
    assert len(await messages(pool, "trip_summary")) == 2  # one by email at confirmation, one to the new chat

    await courier.send_due()
    to_chat = [r for r in replies if r["chat_id"] == 555 and r["text"].startswith("Your trip")]
    assert to_chat and all(r.get("parse_mode") is None for r in replies)
    assert TOKEN not in caplog.text and token not in caplog.text


async def test_expired_or_guessed_links_and_group_chats(call, pool, bot):
    await use(call, "find_booking", **KABIR)
    await save(call, EMAIL, PHONE)
    await use(call, "confirm_contact_code", code=await latest_code(pool))
    token = re.search(r"start=([\w-]+)", (await messages(pool, "telegram_link"))[0]["body"]).group(1)
    replies: list = []
    courier = courier_mod.Courier(pool, "platform", None, telegram(replies))
    await courier.handle_update(start(9, f"/start {token}", chat_type="group"))
    assert replies == []  # groups are ignored entirely
    await courier.handle_update(start(9, "/start " + c.new_link_token()))
    await platform(pool, "UPDATE traveller_contacts SET link_expires_at = now() - interval '1 second' "
                         "WHERE channel = 'telegram' RETURNING 1")  # fmt: skip
    await courier.handle_update(start(9, f"/start {token}"))
    assert [r["text"] for r in replies] == [courier_mod.LINK_FAILED, courier_mod.LINK_FAILED]
    (tg,) = await platform(pool, "SELECT status FROM traveller_contacts WHERE channel = 'telegram'")
    assert tg["status"] == "pending"


async def test_stop_revokes_the_chat(call, pool, bot):
    await use(call, "find_booking", **KABIR)
    await save(call, EMAIL, PHONE)
    await use(call, "confirm_contact_code", code=await latest_code(pool))
    token = re.search(r"start=([\w-]+)", (await messages(pool, "telegram_link"))[0]["body"]).group(1)
    replies: list = []
    courier = courier_mod.Courier(pool, "platform", None, telegram(replies))
    await courier.handle_update(start(42, f"/start {token}"))
    await courier.handle_update(start(42, "/stop"))
    (tg,) = await platform(pool, "SELECT status FROM traveller_contacts WHERE channel = 'telegram'")
    assert tg["status"] == "revoked" and replies[-1]["text"] == courier_mod.STOPPED


# --- suppliers never see traveller contacts ---


@pytest.fixture
async def roadway_excerpts_on(pool):
    """Excerpts on for Roadway (the strictest case), removed afterwards: the seed does not reset platform settings."""
    async with tenant_tx(pool, "platform") as conn:
        await conn.execute("INSERT INTO partner_settings (tenant_id, supplier_tenant_id, share_excerpts) "
                           "VALUES ('platform', 'roadway', true) ON CONFLICT (tenant_id, supplier_tenant_id) "
                           "DO UPDATE SET share_excerpts = true")  # fmt: skip
    yield
    async with tenant_tx(pool, "platform") as conn:
        await conn.execute("DELETE FROM partner_settings WHERE supplier_tenant_id = 'roadway'")


async def test_supplier_rows_never_hold_the_travellers_email_or_phone(call, pool, bot, roadway_excerpts_on):
    await use(call, "find_booking", **KABIR)
    call.heard_caller("send it to kabir dot m at example dot com and telegram plus nine one nine eight seven six "
                      "five four three two one zero")  # fmt: skip
    await save(call, EMAIL, PHONE)
    await use(call, "confirm_contact_code", code=await latest_code(pool))
    call.heard_caller("Now cancel the car please.")
    await use(call, "prepare_cancellation", item=1)
    call.heard_agent("The car can be cancelled for free. Shall I?")
    await call.close()
    async with tenant_tx(pool, "roadway") as conn:
        rows = [dict(r) for r in await conn.fetch("SELECT * FROM partner_calls WHERE conversation_id = $1",
                                                  call.conversation_id)]  # fmt: skip
    assert rows
    dump = json.dumps(rows, default=str).lower()
    for secret in (EMAIL, "example dot com", "9876543210", "nine eight seven six"):
        assert secret not in dump
