"""Traveller accounts: signing in on the web portal with a code sent by email, and what an account may see.

Who calls what (apps/traveller):
  POST /api/auth/code    -> request_code()     a challenge id for the browser and a code for the email
  POST /api/auth/verify  -> verify_code()      a session token for the cookie
  POST /api/me/name      -> set_name()         first sign-in only: creates the customer record
  every request, /talk   -> session_account()  Account or None
  GET  /api/trips        -> trips()            the account's own trips
  POST /api/auth/logout  -> revoke()

There are no passwords: a code proves the inbox, which is also what makes the address a verified contact, the only
kind trip data may be sent to (CONSTRAINTS #14). Codes and sessions are stored as hashes and are only reachable as the
traveller_auth role (migration 006); customers, contacts and trips are read and written as travel_app like everywhere
else. Both roles are used inside one transaction where the two must agree (_as).
"""

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import asyncpg

from .access import token_hash
from .db import tenant_tx
from .delivery import contacts as c
from .travel.backend import Trip
from .travel.trips import _load

CODE_TTL = timedelta(minutes=10)
MAX_CODE_ATTEMPTS = 5
MAX_CODES_PER_HOUR = 5
MAX_CODES_PER_DAY = 10  # per address: the page cannot be used to flood someone's inbox
SESSION_LIFETIME = timedelta(days=14)
TRIPS_SHOWN = 20


@dataclass(frozen=True)
class Account:
    """A signed-in traveller. customer_ids are the customer records that are theirs, the account's own first; empty
    until they have given their name (needs_name)."""

    account_id: str
    email: str
    first_name: str | None
    last_name: str | None
    customer_ids: tuple[str, ...] = ()

    @property
    def needs_name(self) -> bool:
        return not self.customer_ids

    @property
    def name(self) -> str:
        return f"{self.first_name or ''} {self.last_name or ''}".strip()


class TooManyCodes(Exception):
    """This address was sent too many codes recently."""


class CodeRefused(Exception):
    """reason: 'wrong', or 'expired' (also used, unknown, or out of tries): the traveller needs a new code."""

    def __init__(self, reason: Literal["wrong", "expired"]):
        super().__init__(reason)
        self.reason = reason


async def _as(conn: asyncpg.Connection, role: Literal["travel_app", "traveller_auth"]) -> None:
    await conn.execute(f"SET LOCAL ROLE {role}")


@asynccontextmanager
async def _auth_tx(pool: asyncpg.Pool, tenant_id: str) -> AsyncIterator[asyncpg.Connection]:
    async with tenant_tx(pool, tenant_id) as conn:
        await _as(conn, "traveller_auth")
        yield conn


# --- signing in ---


async def request_code(pool: asyncpg.Pool, tenant_id: str, email: str) -> tuple[str, str]:
    """(challenge id, code) for a normalised address (contacts.normalize_email). The caller sends the code by email
    and gives the browser only the challenge id. Raises TooManyCodes."""
    code = c.new_code()
    async with _auth_tx(pool, tenant_id) as conn:
        # One request at a time per address, so parallel requests cannot all pass the count.
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('traveller-code:' || $1))", email)
        await conn.execute("DELETE FROM traveller_login_codes WHERE created_at < now() - interval '2 days'")
        sent = await conn.fetchrow(
            """SELECT count(*) AS day, count(*) FILTER (WHERE created_at > now() - interval '1 hour') AS hour
               FROM traveller_login_codes WHERE email = $1 AND created_at > now() - interval '1 day'""",
            email,
        )
        if sent["hour"] >= MAX_CODES_PER_HOUR or sent["day"] >= MAX_CODES_PER_DAY:
            raise TooManyCodes
        challenge_id = str(await conn.fetchval(
            """INSERT INTO traveller_login_codes (tenant_id, email, expires_at) VALUES ($1, $2, $3)
               RETURNING challenge_id""",
            tenant_id, email, datetime.now(UTC) + CODE_TTL,
        ))  # fmt: skip
        await conn.execute("UPDATE traveller_login_codes SET code_hash = $2 WHERE challenge_id = $1::uuid",
                           challenge_id, c.code_hash(challenge_id, code))  # fmt: skip
    return challenge_id, code


async def verify_code(pool: asyncpg.Pool, tenant_id: str, challenge_id: str, code: str) -> str:
    """Trade a right code for a new session token (for the cookie). Creates the account on a first sign-in."""
    refused = await _check_code(pool, tenant_id, challenge_id, c.normalize_code(code))
    if isinstance(refused, CodeRefused):  # raised only now: the failed try must be committed, not rolled back
        raise refused
    email = refused
    token = secrets.token_urlsafe(32)
    async with _auth_tx(pool, tenant_id) as conn:
        account = await conn.fetchrow(
            """INSERT INTO traveller_accounts (tenant_id, email) VALUES ($1, $2)
               ON CONFLICT (tenant_id, email) DO UPDATE SET last_login_at = now() RETURNING *""",
            tenant_id, email,
        )  # fmt: skip
        await _provide_customer(conn, tenant_id, account)
        await _as(conn, "traveller_auth")
        await conn.execute(
            "INSERT INTO traveller_sessions (tenant_id, token_hash, account_id, expires_at) VALUES ($1, $2, $3, $4)",
            tenant_id, token_hash(token), account["account_id"], datetime.now(UTC) + SESSION_LIFETIME,
        )  # fmt: skip
    return token


async def _check_code(pool: asyncpg.Pool, tenant_id: str, challenge_id: str, code: str) -> str | CodeRefused:
    """The email this code proves, with the code used up; or why not, with the try counted."""
    async with _auth_tx(pool, tenant_id) as conn:
        row = await conn.fetchrow(
            "SELECT * FROM traveller_login_codes WHERE challenge_id = $1::uuid FOR UPDATE", challenge_id
        )
        if (row is None or row["code_hash"] is None or row["expires_at"] <= datetime.now(UTC)
                or row["attempts"] >= MAX_CODE_ATTEMPTS):  # fmt: skip
            return CodeRefused("expired")
        if not secrets.compare_digest(row["code_hash"], c.code_hash(challenge_id, code)):
            await conn.execute(
                "UPDATE traveller_login_codes SET attempts = attempts + 1 WHERE challenge_id = $1::uuid", challenge_id
            )
            return CodeRefused("wrong" if row["attempts"] + 1 < MAX_CODE_ATTEMPTS else "expired")
        await conn.execute("UPDATE traveller_login_codes SET code_hash = NULL WHERE challenge_id = $1::uuid",
                           challenge_id)  # fmt: skip
        return row["email"]


async def set_name(pool: asyncpg.Pool, tenant_id: str, account: Account, first_name: str, last_name: str) -> None:
    """Finish a first sign-in. Does nothing for an account that already has its customer record."""
    async with _auth_tx(pool, tenant_id) as conn:
        row = await conn.fetchrow("SELECT * FROM traveller_accounts WHERE account_id = $1::uuid FOR UPDATE",
                                  account.account_id)  # fmt: skip
        if row is None or row["customer_id"]:
            return
        row = await conn.fetchrow(
            "UPDATE traveller_accounts SET first_name = $2, last_name = $3 WHERE account_id = $1 RETURNING *",
            row["account_id"], first_name, last_name,
        )  # fmt: skip
        await _provide_customer(conn, tenant_id, row)


async def session_account(pool: asyncpg.Pool, tenant_id: str, token: str | None) -> Account | None:
    if not token or len(token) > 200:
        return None
    async with _auth_tx(pool, tenant_id) as conn:
        row = await conn.fetchrow(
            """SELECT a.* FROM traveller_sessions s JOIN traveller_accounts a USING (tenant_id, account_id)
               WHERE s.token_hash = $1 AND s.revoked_at IS NULL AND s.expires_at > now()""",
            token_hash(token),
        )
        if row is None:
            return None
        customer_id = await _provide_customer(conn, tenant_id, row)
        ids: list[str] = []
        if customer_id:
            row = await conn.fetchrow("SELECT * FROM traveller_accounts WHERE account_id = $1", row["account_id"])
            others = [str(o["customer_id"]) for o in await _proven_customers(conn, row["email"])]
            ids = [customer_id, *(o for o in others if o != customer_id)]
    return Account(str(row["account_id"]), row["email"], row["first_name"], row["last_name"], tuple(ids))


async def revoke(pool: asyncpg.Pool, tenant_id: str, token: str | None) -> None:
    if token:
        async with _auth_tx(pool, tenant_id) as conn:
            await conn.execute("UPDATE traveller_sessions SET revoked_at = now() WHERE token_hash = $1",
                               token_hash(token))  # fmt: skip


# --- which customer records are theirs ---


async def _proven_customers(conn: asyncpg.Connection, email: str) -> list[asyncpg.Record]:
    """Customer records whose owner has already proven this inbox on a phone call.

    Deliberately strict. An address merely spoken on a call (travel_customers.email, a pending contact) proves nothing,
    and neither does being a later contact on a record someone else confirmed first: with either, a caller could plant
    an address and read another traveller's trips. So: the record's first confirmed email is this one, and the record
    does not carry a different address."""
    return await conn.fetch(
        """SELECT cu.customer_id, cu.first_name, cu.last_name
           FROM traveller_contacts t JOIN travel_customers cu USING (customer_id)
           WHERE t.channel = 'email' AND t.address = $1 AND t.status = 'verified'
             AND (cu.email IS NULL OR lower(cu.email) = $1)
             AND NOT EXISTS (SELECT 1 FROM traveller_contacts o
                             WHERE o.customer_id = t.customer_id AND o.channel = 'email'
                               AND o.contact_id <> t.contact_id AND o.verified_at <= t.verified_at)
           ORDER BY cu.created_at, cu.customer_id""",
        email,
    )


async def _provide_customer(conn: asyncpg.Connection, tenant_id: str, account: asyncpg.Record) -> str | None:
    """The account's customer id, linking or creating the record when it has none (a first sign-in, or a demo reset
    deleted it). None while the traveller still has to give their name. Leaves the connection as travel_app."""
    await _as(conn, "travel_app")
    email = account["email"]
    if account["customer_id"] and await conn.fetchval(
        "SELECT 1 FROM travel_customers WHERE customer_id = $1", account["customer_id"]
    ):
        return str(account["customer_id"])
    # Two requests of one new session must not both create a record.
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('traveller-customer:' || $1))", email)
    current = await conn.fetchrow("SELECT * FROM traveller_accounts WHERE email = $1", email)
    if current["customer_id"] != account["customer_id"]:
        return str(current["customer_id"])
    known = await _proven_customers(conn, email)
    if known:
        customer_id, first, last = known[0]["customer_id"], known[0]["first_name"], known[0]["last_name"]
        first, last = account["first_name"] or first, account["last_name"] or last
    elif account["first_name"] and account["last_name"]:
        first, last = account["first_name"], account["last_name"]
        # An address already on another record was only ever spoken (see _proven_customers): that record keeps it, and
        # the account still shows the traveller's email.
        customer_id = await conn.fetchval(
            """INSERT INTO travel_customers (tenant_id, first_name, last_name, email)
               SELECT $1, $2, $3, CASE WHEN EXISTS (SELECT 1 FROM travel_customers WHERE lower(email) = $4)
                                       THEN NULL ELSE $4 END RETURNING customer_id""",
            tenant_id, first, last, email,
        )  # fmt: skip
        await conn.execute(
            """INSERT INTO traveller_contacts (tenant_id, customer_id, channel, address, status, verified_at)
               VALUES ($1, $2, 'email', $3, 'verified', now())""",
            tenant_id, customer_id, email,
        )  # fmt: skip
    else:
        return None
    await _as(conn, "traveller_auth")
    await conn.execute(
        "UPDATE traveller_accounts SET customer_id = $2, first_name = $3, last_name = $4 WHERE account_id = $1",
        account["account_id"], customer_id, first, last,
    )  # fmt: skip
    await _as(conn, "travel_app")
    return str(customer_id)


# --- their trips ---


async def trips(pool: asyncpg.Pool, tenant_id: str, account: Account) -> list[Trip]:
    """The account's trips, newest first."""
    async with tenant_tx(pool, tenant_id) as conn:
        rows = await conn.fetch(
            """SELECT reference FROM travel_trips WHERE customer_id = ANY($1::uuid[])
               ORDER BY created_at DESC, reference LIMIT $2""",
            list(account.customer_ids), TRIPS_SHOWN,
        )  # fmt: skip
        return [await _load(conn, r["reference"]) for r in rows]
