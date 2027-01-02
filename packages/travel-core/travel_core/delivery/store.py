"""Traveller contacts and the outbox, in the database. Every function takes a connection already inside the
platform's own tenant transaction (db.tenant_tx), so RLS keeps each one to the platform's customers.

Who calls what:
  gateway commit_contact        -> save()            pending contacts + a code email (+ a notice to old contacts)
  gateway confirm_contact_code  -> confirm_code()    email verified -> trip summary + Telegram link emails
  gateway commit_booking        -> email_trip()      booking confirmation, to the customer's verified emails at once
  gateway send_trip_email       -> email_trip()      the caller asked for it (also the web page's "Email me this")
  gateway Conversation.close()  -> after_call()      this call's transcript (+ trip summary after a write)
  courier (Telegram /start)     -> link_chat()       Telegram contact verified with its chat id
  courier (Telegram /stop)      -> revoke_chat()
  courier                       -> claim_due() / mark_sent() / mark_failed() / mark_suppressed()

Scope rules (spec §3): a message names one customer and one of that customer's contacts; trip data and transcripts
go only to verified contacts; transcripts only of calls that ended after the contact was verified. The courier checks
the contact again at send time (check_scope), because a contact can be revoked after a message was queued.
"""

import os
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import asyncpg

from ..tools.text import money
from ..tools.trip_tools import CURRENCY, _item_line
from ..travel.trips import _load
from . import contacts as c

CODE_TTL = timedelta(hours=24)
LINK_TTL = timedelta(hours=24)
MAX_CODE_ATTEMPTS = 5
MAX_CODES_PER_DAY = 3
MAX_SEND_ATTEMPTS = 5
LEASE = timedelta(minutes=5)  # a claimed message is retried after this if the courier died mid-send
TZ = ZoneInfo("Asia/Kolkata")
# Signature at the foot of every plain-text email and Telegram message. Mail clients turn a bare domain into a link,
# so this carries the full URL of the deployed traveller page rather than the "travel.voice.ai" name.
BRAND = "Dora · https://dora.34-75-118-95.sslip.io/"
WRITE_OUTCOMES = ("booked", "changed", "cancelled")


def bot_username() -> str | None:
    """Set with TELEGRAM_BOT_TOKEN; without it no Telegram link can be built."""
    name = (os.environ.get("TELEGRAM_BOT_USERNAME") or "").lstrip("@").strip()
    return name or None


# --- on the call ---


async def save(conn: asyncpg.Connection, tenant_id: str, customer_id: str, conversation_id, email: str | None,
               phone: str | None) -> dict:  # fmt: skip
    """Store confirmed-by-voice contacts as pending. Returns {"email": status, "telegram": status} with statuses
    'code_sent', 'already_verified', 'waiting_for_email', 'link_sent' or 'unavailable'."""
    out: dict[str, str] = {}
    if email:
        row, is_new = await _upsert(conn, tenant_id, customer_id, "email", email, conversation_id)
        recent = await conn.fetchval(
            """SELECT count(*) FROM traveller_messages
               WHERE contact_id = $1 AND kind = 'verify_code' AND created_at > now() - interval '24 hours'""",
            row["contact_id"],
        )
        if row["status"] == "verified":
            out["email"] = "already_verified"
        elif recent >= MAX_CODES_PER_DAY:  # nobody can use Dora to flood an inbox with code emails
            out["email"] = "too_many_codes"
        else:
            code = c.new_code()
            await conn.execute(
                """UPDATE traveller_contacts SET code_hash = $2, code_expires_at = $3, code_attempts = 0
                   WHERE contact_id = $1""",
                row["contact_id"], c.code_hash(str(row["contact_id"]), code), datetime.now(UTC) + CODE_TTL,
            )  # fmt: skip
            await enqueue(conn, tenant_id, row["contact_id"], customer_id, "verify_code",
                          f"code:{row['contact_id']}:{c.code_hash('dedupe', code).hex()[:16]}",
                          "Your confirmation code", _code_body(code))  # fmt: skip
            out["email"] = "code_sent"
        if is_new:
            await _notify_existing(conn, tenant_id, customer_id, row["contact_id"], "email", email)
    if phone:
        row, is_new = await _upsert(conn, tenant_id, customer_id, "telegram", phone, conversation_id)
        if row["status"] == "verified":
            out["telegram"] = "already_verified"
        elif not bot_username():
            out["telegram"] = "unavailable"
        else:
            sent = await issue_telegram_links(conn, tenant_id, customer_id)
            out["telegram"] = "link_sent" if sent else "waiting_for_email"
        if is_new:
            await _notify_existing(conn, tenant_id, customer_id, row["contact_id"], "telegram", phone)
    return out


async def confirm_code(conn: asyncpg.Connection, tenant_id: str, customer_id: str, spoken: str,
                       trip_reference: str | None, just_booked: bool = False) -> str:  # fmt: skip
    """'verified', 'wrong', 'locked' (too many tries), or 'none' (no live code for this customer). just_booked: the
    trip was booked on this call, so what follows is its booking confirmation rather than a trip summary.

    A wrong code counts a try on every live code of this customer, so a guesser cannot spread guesses across
    several pending addresses."""
    code = c.normalize_code(spoken)
    now = datetime.now(UTC)
    rows = await conn.fetch(
        """SELECT contact_id, code_hash, code_expires_at, code_attempts FROM traveller_contacts
           WHERE customer_id = $1 AND channel = 'email' AND status = 'pending' AND code_hash IS NOT NULL
           FOR UPDATE""",
        customer_id,
    )
    live = [r for r in rows if r["code_expires_at"] > now and r["code_attempts"] < MAX_CODE_ATTEMPTS]
    if not live:
        return "locked" if any(r["code_attempts"] >= MAX_CODE_ATTEMPTS for r in rows) else "none"
    match = next((r for r in live if c.code_hash(str(r["contact_id"]), code) == r["code_hash"]), None)
    if match is None:
        await conn.execute(
            "UPDATE traveller_contacts SET code_attempts = code_attempts + 1 WHERE contact_id = ANY($1::uuid[])",
            [r["contact_id"] for r in live],
        )
        return "wrong"
    await conn.execute(
        """UPDATE traveller_contacts SET status = 'verified', verified_at = now(), code_hash = NULL,
               code_expires_at = NULL, code_attempts = 0 WHERE contact_id = $1""",
        match["contact_id"],
    )
    if trip_reference:
        await enqueue_trip_summary(conn, tenant_id, match["contact_id"], customer_id, trip_reference,
                                   booked=just_booked)  # fmt: skip
    await issue_telegram_links(conn, tenant_id, customer_id)
    return "verified"


async def issue_telegram_links(conn: asyncpg.Connection, tenant_id: str, customer_id: str) -> bool:
    """A one-time t.me link for each pending Telegram contact, emailed to every verified email of the customer.
    False when there is no verified email yet or no bot configured (the link waits)."""
    bot = bot_username()
    emails = await conn.fetch(
        """SELECT contact_id FROM traveller_contacts
           WHERE customer_id = $1 AND channel = 'email' AND status = 'verified'""",
        customer_id,
    )
    pending = await conn.fetch(
        """SELECT contact_id FROM traveller_contacts
           WHERE customer_id = $1 AND channel = 'telegram' AND status = 'pending'""",
        customer_id,
    )
    if not bot or not emails or not pending:
        return False
    for tg in pending:
        token = c.new_link_token()
        await conn.execute(
            "UPDATE traveller_contacts SET link_hash = $2, link_expires_at = $3 WHERE contact_id = $1",
            tg["contact_id"], c.link_hash(token), datetime.now(UTC) + LINK_TTL,
        )  # fmt: skip
        for em in emails:
            await enqueue(conn, tenant_id, em["contact_id"], customer_id, "telegram_link",
                          f"tglink:{tg['contact_id']}:{c.link_hash(token).hex()[:16]}:{em['contact_id']}",
                          "Connect Telegram to get your trip updates",
                          _link_body(f"https://t.me/{bot}?start={token}"))  # fmt: skip
    return True


async def after_call(conn: asyncpg.Connection, tenant_id: str, conversation_id) -> int:
    """At hang-up: this call's transcript to every contact of the caller's customer that was verified before the
    call ended, and the trip summary too when the call booked, changed or cancelled. Returns messages queued."""
    call = await conn.fetchrow(
        """SELECT conversation_id, direction, customer_id, booking_reference, outcome, started_at, ended_at, summary
           FROM conversations WHERE conversation_id = $1""",
        conversation_id,
    )
    if call is None or call["customer_id"] is None or call["ended_at"] is None:
        return 0
    verified = await conn.fetch(
        """SELECT contact_id FROM traveller_contacts
           WHERE customer_id = $1 AND status = 'verified' AND verified_at <= $2""",
        call["customer_id"], call["ended_at"],
    )  # fmt: skip
    queued = 0
    if verified and call["direction"] != "browser":  # on the web page they read the transcript as it happened
        turns = await conn.fetch(
            "SELECT role, text FROM call_turns WHERE conversation_id = $1 ORDER BY seq", conversation_id
        )
        for v in verified:
            queued += await enqueue(conn, tenant_id, v["contact_id"], call["customer_id"], "call_transcript",
                                    f"transcript:{conversation_id}:{v['contact_id']}", "Your call with Dora",
                                    _transcript_body(call, turns))  # fmt: skip
    if call["outcome"] in WRITE_OUTCOMES and call["booking_reference"]:
        # To the trip's own customer, who on the web may not be the person who made the change (they can open a trip
        # with its reference and a traveller's name, as on the phone).
        for v in await conn.fetch(
            """SELECT t.contact_id, t.customer_id FROM traveller_contacts t JOIN travel_trips p USING (customer_id)
               WHERE p.reference = $1 AND t.status = 'verified' AND t.verified_at <= $2""",
            call["booking_reference"], call["ended_at"],
        ):  # fmt: skip
            queued += await enqueue_trip_summary(conn, tenant_id, v["contact_id"], v["customer_id"],
                                                 call["booking_reference"])  # fmt: skip
    return queued


async def email_trip(conn: asyncpg.Connection, tenant_id: str, reference: str, *, booked: bool = False,
                     again: str | None = None) -> int:  # fmt: skip
    """Email a trip to every verified email of the customer it belongs to, now. Returns how many addresses that is
    (0 = none is verified), whether or not the same email was queued before.

    again: a key for an explicit request, which may repeat an email already sent, once per key."""
    trip = await _load(conn, reference)
    if trip is None:
        return 0
    contacts = await conn.fetch(
        """SELECT contact_id FROM traveller_contacts
           WHERE customer_id = $1::uuid AND channel = 'email' AND status = 'verified'""",
        trip.customer_id,
    )
    for r in contacts:
        key = f"trip:again:{again}:{reference}:v{trip.version}:{r['contact_id']}" if again else None
        await enqueue_trip_summary(conn, tenant_id, r["contact_id"], trip.customer_id, reference, key, booked=booked)
    return len(contacts)


async def enqueue_trip_summary(conn: asyncpg.Connection, tenant_id: str, contact_id, customer_id, reference: str,
                               dedupe_key: str | None = None, *, booked: bool = False) -> int:  # fmt: skip
    """By default each version of a trip goes to a contact once, so the confirmation sent when it was booked is not
    followed by the same details at hang-up."""
    trip = await _load(conn, reference)
    # Only the customer's own trip: a stale reference or another customer's trip is never summarised to them.
    if trip is None or str(trip.customer_id) != str(customer_id):
        return 0
    kind, subject = ("booking_confirmation", "Booking confirmed") if booked else ("trip_summary", "Your trip")
    return await enqueue(conn, tenant_id, contact_id, customer_id, kind,
                         dedupe_key or f"trip:{reference}:v{trip.version}:{contact_id}",
                         f"{subject} {trip.reference}", _trip_body(trip, booked), reference)  # fmt: skip


async def has_account(conn: asyncpg.Connection, customer_id: str) -> bool:
    return bool(await conn.fetchval("SELECT 1 FROM traveller_accounts WHERE customer_id = $1", customer_id))


async def enqueue(conn: asyncpg.Connection, tenant_id: str, contact_id, customer_id, kind: str, dedupe_key: str,
                  subject: str, body: str, reference: str | None = None) -> int:  # fmt: skip
    """1 if queued, 0 if a message with this dedupe key exists already (a retried close, a repeated tool call)."""
    status = await conn.execute(
        """INSERT INTO traveller_messages (tenant_id, contact_id, customer_id, kind, dedupe_key, subject, body,
               reference)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT (tenant_id, dedupe_key) DO NOTHING""",
        tenant_id, contact_id, customer_id, kind, dedupe_key[:200], subject[:200], body, reference,
    )  # fmt: skip
    return int(status.split()[-1])


# --- Telegram ---


async def link_chat(conn: asyncpg.Connection, token: str, chat_id: int) -> dict | None:
    """Burn a valid deep-link token and verify its Telegram contact with this chat. None for an unknown, used or
    expired token (the caller answers the same generic line for all three)."""
    if not token or len(token) > 64:
        return None
    row = await conn.fetchrow(
        """UPDATE traveller_contacts SET status = 'verified', verified_at = now(), telegram_chat_id = $2,
               link_hash = NULL, link_expires_at = NULL
           WHERE link_hash = $1 AND channel = 'telegram' AND status = 'pending' AND link_expires_at > now()
           RETURNING contact_id, customer_id, tenant_id, added_conversation_id""",
        c.link_hash(token), chat_id,
    )  # fmt: skip
    return dict(row) if row else None


async def revoke_chat(conn: asyncpg.Connection, chat_id: int) -> int:
    status = await conn.execute(
        """UPDATE traveller_contacts SET status = 'revoked', link_hash = NULL
           WHERE channel = 'telegram' AND telegram_chat_id = $1 AND status <> 'revoked'""",
        chat_id,
    )
    return int(status.split()[-1])


async def trip_of_conversation(conn: asyncpg.Connection, conversation_id) -> str | None:
    if conversation_id is None:
        return None
    return await conn.fetchval("SELECT booking_reference FROM conversations WHERE conversation_id = $1",
                               conversation_id)  # fmt: skip


# --- courier side ---


async def claim_due(conn: asyncpg.Connection, limit: int = 10, channel: str | None = None) -> list[dict]:
    """Lease due messages (attempts + 1, retry after LEASE) and return them with their contact. SKIP LOCKED lets two
    couriers run without sending the same message twice in parallel. channel: only messages for that kind of contact,
    leaving the others to a courier that can send them."""
    rows = await conn.fetch(
        """UPDATE traveller_messages m SET attempts = m.attempts + 1, next_attempt_at = now() + $2::interval
           WHERE (m.tenant_id, m.message_id) IN (
               SELECT tenant_id, message_id FROM traveller_messages
               WHERE status = 'queued' AND next_attempt_at <= now()
                 AND ($3::text IS NULL OR contact_id IN (SELECT contact_id FROM traveller_contacts WHERE channel = $3))
               ORDER BY created_at LIMIT $1 FOR UPDATE SKIP LOCKED)
           RETURNING m.*""",
        limit, LEASE, channel,
    )  # fmt: skip
    out = []
    for m in rows:
        contact = await conn.fetchrow("SELECT * FROM traveller_contacts WHERE contact_id = $1", m["contact_id"])
        out.append({"message": dict(m), "contact": dict(contact) if contact else None})
    return out


def check_scope(message: dict, contact: dict | None) -> str | None:
    """None when the message may go to this contact now; otherwise why not."""
    if contact is None:
        return "contact_gone"
    if str(contact["customer_id"]) != str(message["customer_id"]):
        return "customer_mismatch"
    kind = message["kind"]
    if kind == "verify_code":
        return None if contact["channel"] == "email" and contact["status"] == "pending" else "not_pending"
    if contact["status"] != "verified":
        return "not_verified"
    if kind == "telegram_link" and contact["channel"] != "email":
        return "link_not_by_email"
    if contact["channel"] == "telegram" and not contact["telegram_chat_id"]:
        return "no_chat"
    return None


async def mark_sent(conn: asyncpg.Connection, message_id) -> None:
    # The body (codes, transcripts, links) is not kept once delivered: the outbox is not a second archive.
    await conn.execute(
        """UPDATE traveller_messages SET status = 'sent', sent_at = now(), body = '[sent]', last_error = NULL
           WHERE message_id = $1""",
        message_id,
    )


async def mark_suppressed(conn: asyncpg.Connection, message_id, reason: str) -> None:
    await conn.execute(
        "UPDATE traveller_messages SET status = 'suppressed', body = '[suppressed]', last_error = $2 "
        "WHERE message_id = $1",
        message_id, reason[:200],
    )  # fmt: skip


async def mark_failed(conn: asyncpg.Connection, message_id, attempts: int, error: str) -> None:
    """Back off 30 s, 1 min, 2 min, ...; give up after MAX_SEND_ATTEMPTS."""
    if attempts >= MAX_SEND_ATTEMPTS:
        await conn.execute(
            "UPDATE traveller_messages SET status = 'failed', body = '[failed]', last_error = $2 WHERE message_id = $1",
            message_id, error[:200],
        )  # fmt: skip
        return
    await conn.execute(
        "UPDATE traveller_messages SET next_attempt_at = now() + $2::interval, last_error = $3 WHERE message_id = $1",
        message_id, timedelta(seconds=30 * 2 ** (attempts - 1)), error[:200],
    )  # fmt: skip


# --- helpers ---


async def _upsert(conn: asyncpg.Connection, tenant_id: str, customer_id: str, channel: str, address: str,
                  conversation_id) -> tuple[asyncpg.Record, bool]:  # fmt: skip
    """The contact row for this address, created as pending if new; a revoked one comes back as pending."""
    existing = await conn.fetchrow(
        """SELECT * FROM traveller_contacts WHERE customer_id = $1 AND channel = $2 AND address = $3 FOR UPDATE""",
        customer_id, channel, address,
    )  # fmt: skip
    if existing and existing["status"] != "revoked":
        return existing, False
    if existing:
        row = await conn.fetchrow(
            """UPDATE traveller_contacts SET status = 'pending', verified_at = NULL, telegram_chat_id = NULL,
                   added_conversation_id = $2 WHERE contact_id = $1 RETURNING *""",
            existing["contact_id"], conversation_id,
        )  # fmt: skip
        return row, False
    row = await conn.fetchrow(
        """INSERT INTO traveller_contacts (tenant_id, customer_id, channel, address, added_conversation_id)
           VALUES ($1, $2, $3, $4, $5) RETURNING *""",
        tenant_id, customer_id, channel, address, conversation_id,
    )  # fmt: skip
    return row, True


async def _notify_existing(conn: asyncpg.Connection, tenant_id: str, customer_id: str, new_contact_id,
                           channel: str, address: str) -> None:  # fmt: skip
    """Tell the customer's already-verified contacts that a new one was added: someone who passed voice
    verification with a leaked booking reference cannot quietly redirect future trip updates."""
    shown = _mask(channel, address)
    for old in await conn.fetch(
        """SELECT contact_id FROM traveller_contacts
           WHERE customer_id = $1 AND status = 'verified' AND contact_id <> $2""",
        customer_id, new_contact_id,
    ):  # fmt: skip
        await enqueue(conn, tenant_id, old["contact_id"], customer_id, "contact_added",
                      f"added:{new_contact_id}:{old['contact_id']}", "A new contact was added to your trips",
                      f"A new {'email address' if channel == 'email' else 'Telegram number'} ({shown}) was added on a "
                      "call with Dora. If this was not you, call us and ask for a person.\n\n" + BRAND)  # fmt: skip


def _mask(channel: str, address: str) -> str:
    if channel == "email":
        local, _, domain = address.partition("@")
        return f"{local[:1]}•••@{domain}"
    return f"{address[:3]} ••••• {address[-3:]}"


def _code_body(code: str) -> str:
    spaced = " ".join(code)
    return (f"Your code is: {code}\n\nRead it to Dora ({spaced}) to confirm this email address. It works for 24 hours."
            "\nIf you did not ask for this, ignore this email: nothing is sent here until the code is read back."
            f"\n\n{BRAND}")  # fmt: skip


def _link_body(url: str) -> str:
    return (
        f"Open this link on your phone to get your trip details and call transcripts on Telegram:\n{url}\n\n"
        "It works once, for 24 hours. Send /stop to the bot at any time to stop messages.\n\n" + BRAND
    )


def _trip_body(trip, booked: bool = False) -> str:
    lines = ["You're booked.", ""] if booked else []
    lines += [f"Booking reference: {trip.reference}",
              "Keep it: on the phone, Dora asks for it and a traveller's full name.", ""]  # fmt: skip
    lines += [f"Trip {trip.reference} · {trip.status.replace('_', ' ')}",
             "Travellers: " + ", ".join(f"{t.first_name} {t.last_name}" for t in trip.travellers), ""]  # fmt: skip
    total = 0
    for i in trip.items:
        lines.append(f"{i.position + 1}. {_item_line(i.kind, i.summary, i.amount_paid)} · confirmation "
                     f"{i.supplier_confirmation} · {i.status}")  # fmt: skip
        total += i.amount_paid if i.status != "cancelled" else 0
    if trip.service_fee:
        lines.append(f"Service fee: {money(trip.service_fee, CURRENCY)}"
                     + (" (refunded)" if trip.service_fee_refunded else ""))  # fmt: skip
        total += 0 if trip.service_fee_refunded else trip.service_fee
    lines += ["", f"Total: {money(total, CURRENCY)}", "", BRAND]
    return "\n".join(lines)


def _transcript_body(call, turns) -> str:
    when = call["started_at"].astimezone(TZ)
    minutes = max(1, round((call["ended_at"] - call["started_at"]).total_seconds() / 60))
    lines = [f"Call on {when:%d %b %Y at %H:%M} IST · about {minutes} min", f"Summary: {call['summary'] or '-'}",
             "Personal details such as emails and phone numbers are removed from this transcript.", ""]  # fmt: skip
    lines += [f"{'Dora' if t['role'] == 'agent' else 'You'}: {t['text']}" for t in turns]
    lines += ["", BRAND]
    return "\n".join(lines)
