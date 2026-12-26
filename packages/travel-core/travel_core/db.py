"""Postgres access. Every application query goes through tenant_tx, which turns on row-level security."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg

MIGRATIONS = Path(__file__).parent / "migrations"


async def _init_connection(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def create_pool(dsn: str) -> asyncpg.Pool:
    # Small pool: the target host has 1 GB of RAM and at most a couple of concurrent calls.
    return await asyncpg.create_pool(dsn, min_size=1, max_size=5, command_timeout=10, init=_init_connection)


@asynccontextmanager
async def tenant_tx(pool: asyncpg.Pool, tenant_id: str) -> AsyncIterator[asyncpg.Connection]:
    """A transaction that can only see and write one tenant's rows."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE travel_app")
        await conn.execute("SELECT set_config('app.tenant_id', $1, true)", tenant_id)
        yield conn


async def resolve_tenant(pool: asyncpg.Pool, dialled: str) -> str | None:
    """Which tenant owns this dialled number. Called by the voice-gateway webhook before any tenant is known, so it
    goes through the resolve_tenant() SQL function (002_unified.sql), the one read allowed to cross tenants."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE travel_app")
        return await conn.fetchval("SELECT resolve_tenant($1)", dialled.strip())


async def platform_tenant(pool: asyncpg.Pool) -> str | None:
    """The platform account's tenant id (the one tenants row with kind 'platform', migration 004), through the
    platform_tenant() SQL function: like resolve_tenant, a single-id read allowed to cross tenants."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE travel_app")
        return await conn.fetchval("SELECT platform_tenant()")


async def migrate(pool: asyncpg.Pool) -> list[str]:
    """Apply migrations that have not run yet, in filename order."""
    applied = []
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(727001)")
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
        done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in done:
                await conn.execute(path.read_text())
                await conn.execute("INSERT INTO schema_migrations VALUES ($1)", path.name)
                applied.append(path.name)
    return applied
