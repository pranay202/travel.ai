"""Console identity (spec 2026-12-26 RBAC §1, dangers 3, 4 and 6): password hashes, the role/tenant trigger, the
separate console_auth database role, sessions stored as hashes only, lockout and session end rules.

The HTTP side (cookies, 401/403/404, CSRF) is in apps/console/tests/test_rbac.py.
"""

from datetime import UTC, datetime, timedelta

import asyncpg
import pytest

from travel_core import access
from travel_core.db import tenant_tx
from travel_core.testing import PASSWORD, ensure_user


@pytest.fixture(autouse=True)
async def tenants(backend):
    """The seed writes the tenants rows (platform kind 'platform', suppliers kind 'supplier') the trigger checks."""
    return backend


async def _session_row(pool, token):
    async with access.auth_tx(pool) as conn:
        return await conn.fetchrow("SELECT * FROM console_sessions WHERE token_hash = $1", access.token_hash(token))


# --- passwords ---


def test_hash_round_trip_and_wrong_password():
    stored = access.hash_password(PASSWORD)
    assert stored.startswith("scrypt$") and PASSWORD not in stored
    assert access.verify_password(PASSWORD, stored)
    assert not access.verify_password(PASSWORD + "x", stored)
    assert access.hash_password(PASSWORD) != stored  # salted


@pytest.mark.parametrize(
    "stored", ["", "garbage", "bcrypt$1$2$3$4$5", "scrypt$x$8$1$AAAA$AAAA", "scrypt$16384$8$1$!!$!!"]
)
def test_malformed_hash_never_verifies(stored):
    assert not access.verify_password(PASSWORD, stored)


def test_short_password_refused():
    with pytest.raises(ValueError):
        access.check_password_strength("short-pass")


async def test_create_user_refuses_a_short_password(pool):
    with pytest.raises(ValueError):
        await access.create_user(pool, "short@platform.test", "too-short", "platform_admin", "platform")


# --- role/tenant trigger ---


@pytest.mark.parametrize(("role", "tenant"), [("tenant_user", "platform"), ("platform_admin", "skyline")])
async def test_role_must_match_the_kind_of_tenant(pool, role, tenant):
    with pytest.raises(asyncpg.PostgresError):
        await access.create_user(pool, f"{role}@{tenant}.test", PASSWORD, role, tenant)


async def test_unknown_role_refused(pool):
    with pytest.raises(ValueError):
        await access.create_user(pool, "x@platform.test", PASSWORD, "superuser", "platform")  # type: ignore[arg-type]


# --- the database wall: travel_app cannot read console identity ---


@pytest.mark.parametrize("table", ["console_users", "console_sessions", "console_audit"])
async def test_travel_app_has_no_grant_on_console_tables(pool, table):
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with tenant_tx(pool, "platform") as conn:  # the gateway's and every tenant query's role
            await conn.fetch(f"SELECT * FROM {table} LIMIT 1")


# --- sessions ---


async def test_only_the_token_hash_is_stored(pool):
    email = await ensure_user(pool, "hash@platform.test", "platform_admin", "platform")
    token, who = await access.login(pool, email, PASSWORD)
    assert who.role == "platform_admin" and who.tenant_id == "platform"
    row = await _session_row(pool, token)
    assert row is not None and bytes(row["token_hash"]) == access.token_hash(token)
    async with access.auth_tx(pool) as conn:
        dump = " ".join(str(dict(r)) for r in await conn.fetch("SELECT * FROM console_sessions"))
    assert token not in dump


async def test_session_principal_reads_the_user_row_each_time(pool):
    email = await ensure_user(pool, "live@platform.test", "platform_admin", "platform")
    token, _ = await access.login(pool, email, PASSWORD)
    assert (await access.session_principal(pool, token)).email == email
    assert await access.session_principal(pool, None) is None
    assert await access.session_principal(pool, "not-a-token") is None
    assert await access.session_principal(pool, "x" * 500) is None


@pytest.mark.parametrize("ended_by", ["expired", "idle", "revoked", "disabled", "password_changed"])
async def test_a_session_ends(pool, ended_by):
    email = await ensure_user(pool, f"{ended_by}@platform.test", "platform_admin", "platform")
    token, _ = await access.login(pool, email, PASSWORD)
    now = datetime.now(UTC)
    async with access.auth_tx(pool) as conn:
        if ended_by == "expired":
            await conn.execute("UPDATE console_sessions SET expires_at = $2 WHERE token_hash = $1",
                               access.token_hash(token), now - timedelta(seconds=1))  # fmt: skip
        elif ended_by == "idle":
            await conn.execute("UPDATE console_sessions SET last_seen = $2 WHERE token_hash = $1",
                               access.token_hash(token), now - access.SESSION_IDLE - timedelta(seconds=1))  # fmt: skip
    if ended_by == "revoked":
        await access.revoke(pool, token)
    elif ended_by == "disabled":
        assert await access.set_active(pool, email, False)
    elif ended_by == "password_changed":
        assert await access.set_password(pool, email, PASSWORD + " new")
    assert await access.session_principal(pool, token) is None
    if ended_by == "disabled":  # re-enabling does not bring the old session back
        await access.set_active(pool, email, True)
        assert await access.session_principal(pool, token) is None


# --- lockout ---


async def _audit_actions(pool, user_email):
    async with access.auth_tx(pool) as conn:
        return [r["action"] for r in await conn.fetch(
            """SELECT a.action FROM console_audit a JOIN console_users u USING (user_id)
               WHERE u.email = $1 ORDER BY a.at""", user_email)]  # fmt: skip


async def test_five_bad_passwords_lock_the_account(pool):
    email = await ensure_user(pool, "brute@platform.test", "platform_admin", "platform")
    for _ in range(access.MAX_FAILED_LOGINS):
        with pytest.raises(access.LoginRefused):
            await access.login(pool, email, "wrong password!!")
    with pytest.raises(access.LoginRefused):  # the right password while locked: refused
        await access.login(pool, email, PASSWORD)
    actions = await _audit_actions(pool, email)
    assert actions.count("login_failed") == access.MAX_FAILED_LOGINS and actions[-1] == "login_locked"
    async with access.auth_tx(pool) as conn:  # the lock passes
        await conn.execute("UPDATE console_users SET locked_until = now() - interval '1 second' WHERE email = $1",
                           email)  # fmt: skip
    token, _ = await access.login(pool, email, PASSWORD)
    assert await access.session_principal(pool, token) is not None


async def test_unknown_email_is_refused_like_a_wrong_password_and_audited(pool):
    with pytest.raises(access.LoginRefused) as e:
        await access.login(pool, "nobody@nowhere.test", PASSWORD)
    assert str(e.value) == "unknown_email"
    async with access.auth_tx(pool) as conn:
        row = await conn.fetchrow("SELECT * FROM console_audit WHERE action = 'login_failed' ORDER BY at DESC LIMIT 1")
    assert row["user_id"] is None and row["detail"]["reason"] == "unknown_email"


async def test_disabled_user_cannot_log_in(pool):
    email = await ensure_user(pool, "off@platform.test", "platform_admin", "platform", active=False)
    with pytest.raises(access.LoginRefused):
        await access.login(pool, email, PASSWORD)
