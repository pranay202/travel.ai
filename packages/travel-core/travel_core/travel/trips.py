"""Seller-side trips (the platform): the trip, its travellers and items, in the seller's own rows only.

TripStore is used by the tool gateway (trip tools) and reads/writes one tenant per call through tenant_tx; it never
touches a supplier's rows (that is tools/suppliers.py's job). A trip item's `summary` is the seller's copy of what was
bought, for the read-back and the console. The summary builders are shared by the seed loader (mock.seed) and the
trip tools, so seeded and booked trips read back alike. customer_for is shared with MockTravelBackend's bookings.
"""

import secrets
from dataclasses import fields
from datetime import UTC, date

import asyncpg

from ..db import tenant_tx
from ..tools.text import local_time
from .backend import REFERENCE_ALPHABET, ItemKind, Passenger, Trip, TripItem

REFERENCE_LENGTH = 6


async def customer_for(conn: asyncpg.Connection, tenant_id: str, travellers: tuple[Passenger, ...],
                       email: str | None) -> str:  # fmt: skip
    """BUSINESS rule 7: the lead traveller is the customer; an email already on file links to that customer.
    Runs inside the caller's tenant transaction (a seller for trips, the airline for its direct bookings)."""
    if email:
        existing = await conn.fetchval("SELECT customer_id FROM travel_customers WHERE lower(email) = lower($1)", email)
        if existing:
            return str(existing)
    lead = travellers[0]
    customer_id = await conn.fetchval(
        """INSERT INTO travel_customers (tenant_id, first_name, last_name, email)
           VALUES ($1, $2, $3, $4) RETURNING customer_id""",
        tenant_id, lead.first_name, lead.last_name, email,
    )  # fmt: skip
    return str(customer_id)


def _status(items) -> str:
    """All items cancelled = cancelled; some = partly_cancelled; none = confirmed."""
    cancelled = [i["status"] == "cancelled" for i in items]
    if cancelled and all(cancelled):
        return "cancelled"
    return "partly_cancelled" if any(cancelled) else "confirmed"


class TripStore:
    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool

    async def suppliers(self, seller: str, kind: ItemKind) -> list[str]:
        """The seller's own half of the supplier contract: whom it may sell for this kind of item."""
        async with tenant_tx(self._pool, seller) as conn:
            rows = await conn.fetch(
                "SELECT supplier_tenant_id FROM travel_suppliers WHERE kind = $1 ORDER BY supplier_tenant_id", kind
            )
        return [r["supplier_tenant_id"] for r in rows]

    async def service_fee_per_traveller(self, seller: str) -> int:
        async with tenant_tx(self._pool, seller) as conn:
            return await conn.fetchval("SELECT service_fee_per_traveller FROM tenants") or 0

    async def new_reference(self, seller: str) -> str:
        """A trip reference no trip or booking of this seller already uses."""
        async with tenant_tx(self._pool, seller) as conn:
            while True:
                ref = "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(REFERENCE_LENGTH))
                taken = await conn.fetchval(
                    """SELECT EXISTS (SELECT 1 FROM travel_trips WHERE reference = $1)
                           OR EXISTS (SELECT 1 FROM travel_bookings WHERE reference = $1)""",
                    ref,
                )
                if not taken:
                    return ref

    async def get_trip(self, seller: str, reference: str) -> Trip | None:
        async with tenant_tx(self._pool, seller) as conn:
            return await _load(conn, reference)

    async def trip_for_key(self, seller: str, idempotency_key: str) -> Trip | None:
        """The trip a commit with this key already wrote, so a retry returns it instead of booking again."""
        async with tenant_tx(self._pool, seller) as conn:
            ref = await conn.fetchval("SELECT reference FROM travel_trips WHERE idempotency_key = $1", idempotency_key)
            return await _load(conn, ref) if ref else None

    async def create_trip(
        self,
        seller: str,
        reference: str,
        travellers: tuple[Passenger, ...],
        email: str | None,
        customer_id: str | None,
        service_fee: int,
        items: list[TripItem],
        idempotency_key: str,
    ) -> Trip:
        async with tenant_tx(self._pool, seller) as conn:
            customer_id = customer_id or await customer_for(conn, seller, travellers, email)
            await conn.execute(
                """INSERT INTO travel_trips (tenant_id, reference, customer_id, status, service_fee, idempotency_key)
                   VALUES ($1, $2, $3::uuid, $4, $5, $6)""",
                seller, reference, customer_id, _status([{"status": i.status} for i in items]), service_fee,
                idempotency_key,
            )  # fmt: skip
            await conn.executemany(
                "INSERT INTO travel_trip_travellers VALUES ($1, $2, $3, $4, $5)",
                [(seller, reference, i, t.first_name, t.last_name) for i, t in enumerate(travellers)],
            )
            await _insert_items(conn, seller, reference, items)
            return await _load(conn, reference)

    async def add_items(self, seller: str, reference: str, items: list[TripItem]) -> Trip:
        """Items added to an existing trip are numbered after the last one. No service fee is added (rule 10)."""
        async with tenant_tx(self._pool, seller) as conn:
            await conn.execute("SELECT 1 FROM travel_trips WHERE reference = $1 FOR UPDATE", reference)
            start = await conn.fetchval(
                "SELECT coalesce(max(position) + 1, 0) FROM travel_trip_items WHERE reference = $1", reference
            )
            renumbered = [TripItem(start + n, *(getattr(i, f.name) for f in fields(TripItem)[1:]))
                          for n, i in enumerate(items)]  # fmt: skip
            await _insert_items(conn, seller, reference, renumbered)
            return await _touch(conn, reference)

    async def update_item(
        self,
        seller: str,
        reference: str,
        position: int,
        *,
        status: str,
        supplier_confirmation: str | None = None,
        summary: dict | None = None,
        amount_paid: int | None = None,
    ) -> Trip:
        """After a change or cancellation at the supplier: the seller's copy follows, and the trip status with it."""
        async with tenant_tx(self._pool, seller) as conn:
            await conn.execute("SELECT 1 FROM travel_trips WHERE reference = $1 FOR UPDATE", reference)
            await conn.execute(
                """UPDATE travel_trip_items SET status = $3,
                       supplier_confirmation = coalesce($4, supplier_confirmation),
                       summary = coalesce($5, summary), amount_paid = coalesce($6, amount_paid)
                   WHERE reference = $1 AND position = $2""",
                reference, position, status, supplier_confirmation, summary, amount_paid,
            )  # fmt: skip
            return await _touch(conn, reference)

    async def refund_service_fee(self, seller: str, reference: str) -> Trip:
        async with tenant_tx(self._pool, seller) as conn:
            await conn.execute(
                "UPDATE travel_trips SET service_fee_refunded = true, version = version + 1 WHERE reference = $1",
                reference,
            )
            return await _load(conn, reference)


async def _insert_items(conn: asyncpg.Connection, seller: str, reference: str, items: list[TripItem]) -> None:
    await conn.executemany(
        """INSERT INTO travel_trip_items (tenant_id, reference, position, kind, supplier_tenant_id,
               supplier_confirmation, summary, amount_paid, status)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)""",
        [(seller, reference, i.position, i.kind, i.supplier_tenant_id, i.supplier_confirmation, i.summary,
          i.amount_paid, i.status) for i in items],
    )  # fmt: skip


async def _touch(conn: asyncpg.Connection, reference: str) -> Trip:
    """Recompute the trip status from its items and bump its version."""
    items = await conn.fetch("SELECT status FROM travel_trip_items WHERE reference = $1", reference)
    await conn.execute(
        "UPDATE travel_trips SET status = $2, version = version + 1 WHERE reference = $1", reference, _status(items)
    )
    return await _load(conn, reference)


async def _load(conn: asyncpg.Connection, reference: str) -> Trip | None:
    row = await conn.fetchrow("SELECT * FROM travel_trips WHERE reference = $1", reference)
    if row is None:
        return None
    people = await conn.fetch(
        "SELECT first_name, last_name FROM travel_trip_travellers WHERE reference = $1 ORDER BY position", reference
    )
    items = await conn.fetch("SELECT * FROM travel_trip_items WHERE reference = $1 ORDER BY position", reference)
    return Trip(
        reference=row["reference"],
        status=row["status"],
        version=row["version"],
        service_fee=row["service_fee"],
        service_fee_refunded=row["service_fee_refunded"],
        travellers=tuple(Passenger(p["first_name"], p["last_name"]) for p in people),
        items=tuple(TripItem(**{f.name: r[f.name] for f in fields(TripItem)}) for r in items),
        customer_id=str(row["customer_id"]) if row["customer_id"] else None,
    )


def flight_summary(flight, fare_class: str, travellers: int) -> dict:
    """`flight` is a backend.Flight (or anything with its fields)."""
    return {
        "flight_id": flight.flight_id,
        "flight_number": flight.flight_number,
        "from": flight.origin_city,
        "to": flight.destination_city,
        "departs": local_time(flight.departs_at, flight.origin_tz),
        "departs_at": flight.departs_at.astimezone(UTC).isoformat(),  # sortable, for the console
        "fare": fare_class,
        "travellers": travellers,
    }


def stay_summary(hotel_id: str, name: str, city: str, check_in: date, nights: int, rate_plan: str, guests: int) -> dict:
    return {
        "hotel_id": hotel_id,
        "name": name,
        "city": city,
        "check_in": check_in.isoformat(),
        "nights": nights,
        "rate_plan": rate_plan,
        "guests": guests,
    }


def rental_summary(car_id: str, brand: str, category: str, city: str, pickup: date, return_date: date,
                   rate_plan: str) -> dict:  # fmt: skip
    return {
        "car_id": car_id,
        "brand": brand,
        "category": category,
        "city": city,
        "pickup_date": pickup.isoformat(),
        "return_date": return_date.isoformat(),
        "rate_plan": rate_plan,
    }
