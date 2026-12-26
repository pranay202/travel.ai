"""Console identity: users, password hashes, sessions and the login lockout (spec 2026-12-26 RBAC §1).

Who calls what:
  travel-core console-user add|disable|list  (cli.py)        -> create_user / set_active / list_users
  console /admin/api/auth/login              (console auth)  -> login -> a new session token for the cookie
  every console request                      (console auth)  -> session_principal(token) -> Principal or None
  console /admin/api/auth/logout                             -> revoke

Every query here runs as the console_auth database role (auth_tx), never as travel_app: the voice gateway and all
tenant code run as travel_app, which has no grant on these tables (migration 005). Tokens are random 32-byte values;
only their SHA-256 is stored, so a leaked row cannot be replayed as a cookie.
"""

import base64
import hashlib
import hmac
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import asyncpg

Role = Literal["platform_admin", "tenant_user"]
ROLES: tuple[Role, ...] = ("platform_admin", "tenant_user")

SESSION_LIFETIME = timedelta(hours=12)  # absolute: a stolen cookie dies within a working day
SESSION_IDLE = timedelta(hours=2)
MAX_FAILED_LOGINS = 5
LOCK_FOR = timedelta(minutes=15)
MIN_PASSWORD_LENGTH = 12

# scrypt N=2^14, r=8, p=1: ~16 MB and ~50 ms per hash, fine on the 1 GB host and slow enough for an offline attacker.
_N, _R, _P = 2**14, 8, 1
# Used for unknown emails so a failed login costs the same either way (no user enumeration by timing).
_DUMMY_HASH: str | None = None


@dataclass(frozen=True)
class Principal:
    """The signed-in console user, as every request sees it. tenant_id comes from the user row, never the URL."""

    user_id: str
    email: str
    name: str
    role: Role
    tenant_id: str

    @property
    def is_platform(self) -> bool:
        return self.role == "platform_admin"


class LoginRefused(Exception):
    """Wrong email or password, or a locked or disabled account. Callers show one generic message for all of them."""


@asynccontextmanager
async def auth_tx(pool: asyncpg.Pool) -> AsyncIterator[asyncpg.Connection]:
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE console_auth")
        yield conn


# --- passwords ---


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    b64 = base64.b64encode
    return f"scrypt${_N}${_R}${_P}${b64(salt).decode()}${b64(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(expected))  # fmt: skip
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


def check_password_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_hex(16))
    return _DUMMY_HASH


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


# --- users (CLI) ---


async def create_user(pool: asyncpg.Pool, email: str, password: str, role: Role, tenant_id: str, name: str = "") -> str:
    """The database trigger refuses a role/tenant mismatch (platform admin on a supplier, tenant user on the
    platform); asyncpg raises it as RaiseError."""
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    check_password_strength(password)
    async with auth_tx(pool) as conn:
        return str(await conn.fetchval(
            """INSERT INTO console_users (email, name, password_hash, role, tenant_id)
               VALUES (lower($1), $2, $3, $4, $5) RETURNING user_id""",
            email.strip(), name, hash_password(password), role, tenant_id,
        ))  # fmt: skip


async def set_active(pool: asyncpg.Pool, email: str, active: bool) -> bool:
    """Disabling also revokes every open session at once (the next request is refused anyway)."""
    async with auth_tx(pool) as conn:
        user_id = await conn.fetchval(
            "UPDATE console_users SET active = $2 WHERE email = lower($1) RETURNING user_id", email.strip(), active
        )
        if user_id and not active:
            await conn.execute(
                "UPDATE console_sessions SET revoked_at = now() WHERE user_id = $1 AND revoked_at IS NULL", user_id
            )
        return user_id is not None


async def set_password(pool: asyncpg.Pool, email: str, password: str) -> bool:
    """A new password ends every existing session and clears the lockout."""
    check_password_strength(password)
    async with auth_tx(pool) as conn:
        user_id = await conn.fetchval(
            """UPDATE console_users SET password_hash = $2, failed_logins = 0, locked_until = NULL
               WHERE email = lower($1) RETURNING user_id""",
            email.strip(), hash_password(password),
        )  # fmt: skip
        if user_id:
            await conn.execute(
                "UPDATE console_sessions SET revoked_at = now() WHERE user_id = $1 AND revoked_at IS NULL", user_id
            )
        return user_id is not None


async def list_users(pool: asyncpg.Pool) -> list[dict]:
    async with auth_tx(pool) as conn:
        rows = await conn.fetch("SELECT email, name, role, tenant_id, active FROM console_users ORDER BY email")
    return [dict(r) for r in rows]


# --- login, sessions ---


async def login(pool: asyncpg.Pool, email: str, password: str) -> tuple[str, Principal]:
    """Check the password and open a session. Returns (cookie token, principal). Raises LoginRefused for every kind
    of failure; the audit row says which kind."""
    email = (email or "").strip().lower()[:320]
    # Failures must be committed (counter, lock, audit), so they are decided inside the transaction and raised only
    # after it: raising inside would roll the counter back and make the lockout useless.
    refused = await _refusal(pool, email, password or "")
    if refused is not None:
        raise LoginRefused(refused)
    async with auth_tx(pool) as conn:
        user = await conn.fetchrow("SELECT * FROM console_users WHERE email = $1 AND active", email)
        if user is None:  # disabled or removed in the instant between the two transactions
            raise LoginRefused("disabled")
        now = datetime.now(UTC)
        await conn.execute(
            "UPDATE console_users SET failed_logins = 0, locked_until = NULL WHERE user_id = $1", user["user_id"]
        )
        token = secrets.token_urlsafe(32)
        await conn.execute(
            "INSERT INTO console_sessions (token_hash, user_id, expires_at) VALUES ($1, $2, $3)",
            token_hash(token), user["user_id"], now + SESSION_LIFETIME,
        )  # fmt: skip
        await _audit(conn, user["user_id"], "login_ok", {})
        return token, _principal(user)


async def _refusal(pool: asyncpg.Pool, email: str, password: str) -> str | None:
    """None when the password is right for an active, unlocked account; otherwise why not (for the audit only)."""
    async with auth_tx(pool) as conn:
        # FOR UPDATE: two parallel guesses cannot both read failed_logins = 4 and both get a fifth try.
        user = await conn.fetchrow("SELECT * FROM console_users WHERE email = $1 FOR UPDATE", email)
        if user is None:
            verify_password(password, _dummy_hash())
            await _audit(conn, None, "login_failed", {"email": email, "reason": "unknown_email"})
            return "unknown_email"
        now = datetime.now(UTC)
        if user["locked_until"] and user["locked_until"] > now:
            verify_password(password, _dummy_hash())
            await _audit(conn, user["user_id"], "login_locked", {})
            return "locked"
        if not verify_password(password, user["password_hash"]):
            failed = user["failed_logins"] + 1
            locked = now + LOCK_FOR if failed >= MAX_FAILED_LOGINS else None
            await conn.execute(
                "UPDATE console_users SET failed_logins = $2, locked_until = $3 WHERE user_id = $1",
                user["user_id"], 0 if locked else failed, locked,
            )  # fmt: skip
            await _audit(conn, user["user_id"], "login_failed", {"reason": "password", "locked": bool(locked)})
            return "password"
        if not user["active"]:
            await _audit(conn, user["user_id"], "login_failed", {"reason": "disabled"})
            return "disabled"
        return None


async def session_principal(pool: asyncpg.Pool, token: str | None) -> Principal | None:
    """The user behind a cookie token, or None when the session is unknown, expired, idle too long, revoked, or the
    user is disabled. Re-reads the user row on every request so role and tenant changes apply at once."""
    if not token or len(token) > 200:
        return None
    async with auth_tx(pool) as conn:
        row = await conn.fetchrow(
            """SELECT u.*, s.last_seen, s.expires_at, s.revoked_at
               FROM console_sessions s JOIN console_users u USING (user_id) WHERE s.token_hash = $1""",
            token_hash(token),
        )
        now = datetime.now(UTC)
        if (row is None or row["revoked_at"] is not None or row["expires_at"] <= now
                or row["last_seen"] + SESSION_IDLE <= now or not row["active"]):  # fmt: skip
            return None
        await conn.execute("UPDATE console_sessions SET last_seen = now() WHERE token_hash = $1", token_hash(token))
        return _principal(row)


async def revoke(pool: asyncpg.Pool, token: str | None) -> None:
    if not token:
        return
    async with auth_tx(pool) as conn:
        user_id = await conn.fetchval(
            "UPDATE console_sessions SET revoked_at = now() WHERE token_hash = $1 AND revoked_at IS NULL "
            "RETURNING user_id",
            token_hash(token),
        )
        if user_id:
            await _audit(conn, user_id, "logout", {})


async def audit(pool: asyncpg.Pool, principal: Principal, action: str, detail: dict) -> None:
    async with auth_tx(pool) as conn:
        await _audit(conn, principal.user_id, action, detail)


async def _audit(conn: asyncpg.Connection, user_id, action: str, detail: dict) -> None:
    await conn.execute("INSERT INTO console_audit (user_id, action, detail) VALUES ($1, $2, $3)", user_id, action,
                       detail)  # fmt: skip


def _principal(row) -> Principal:
    return Principal(str(row["user_id"]), row["email"], row["name"], row["role"], row["tenant_id"])
