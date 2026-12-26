"""Mock airline: the TravelBackend contract on Postgres tables, with seeded demo data.

Every method opens its own tenant_tx, so row-level security scopes it to one tenant. Called by: tools.gateway
(the contract methods), cli (seed, cancel-flight) and demo_history (reuses seed()).
"""

import json
import secrets
from dataclasses import fields
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import asyncpg

from ..db import tenant_tx
from .backend import REFERENCE_ALPHABET, Booking, FareRule, Flight, Passenger, Policy, Quote, TravelError
from .stays import MockStaysMixin, check_grant, price_rental, price_stay
from .trips import customer_for, flight_summary, rental_summary, stay_summary

SEED = Path(__file__).parent / "seed.json"
MAX_PASSENGERS = 9
REFERENCE_LENGTH = 6


def _from_row(cls, row):
    return cls(**{f.name: row[f.name] for f in fields(cls)})


def _flight_id(number: str, on: date) -> str:
    """Flight ids are the number plus the local departure date, e.g. SK101-0115."""
    return f"{number}-{on:%m%d}"


class MockTravelBackend(MockStaysMixin):
    """Flights here; hotels and cars in MockStaysMixin (stays.py). Same pool, same tenant_tx discipline."""

    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool

    # `seller` (keyword-only) is passed only by tools/suppliers.py when a seller acts in this airline's tenant: the
    # airline's own partner_grants row is checked first inside the same transaction, and bookings are limited to
    # the ones that seller sold. Direct sales leave it None and behave as before.

    async def get_booking(self, tenant_id: str, reference: str, *, seller: str | None = None) -> Booking | None:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            return await self._load_booking(conn, reference, seller)

    async def find_flight(
        self, tenant_id: str, flight_number: str, on: date | None, *, seller: str | None = None
    ) -> Flight | None:
        """The flight on that local departure date, or the next one to depart when no date is given."""
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            row = await conn.fetchrow(
                """SELECT * FROM travel_flights
                   WHERE flight_number = $1
                     AND CASE WHEN $2::date IS NULL THEN departs_at > now()
                              ELSE (departs_at AT TIME ZONE origin_tz)::date = $2 END
                   ORDER BY departs_at LIMIT 1""",
                flight_number,
                on,
            )
        return _from_row(Flight, row) if row else None

    async def search_flights(
        self,
        tenant_id: str,
        origin: str,
        destination: str,
        on: date | None,
        passengers: int,
        limit: int,
        *,
        seller: str | None = None,
    ) -> list[Flight]:
        """Bookable flights on a route. Places match an airport code or a city name, as callers say either."""
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            rows = await conn.fetch(
                """SELECT * FROM travel_flights
                   WHERE (upper(origin) = upper($1) OR lower(origin_city) = lower($1))
                     AND (upper(destination) = upper($2) OR lower(destination_city) = lower($2))
                     AND ($3::date IS NULL OR (departs_at AT TIME ZONE origin_tz)::date = $3)
                     AND status <> 'cancelled' AND departs_at > now() AND seats_left >= $4
                   ORDER BY departs_at LIMIT $5""",
                origin.strip(),
                destination.strip(),
                on,
                passengers,
                limit,
            )
        return [_from_row(Flight, r) for r in rows]

    async def fare_rules(self, tenant_id: str, *, seller: str | None = None) -> list[FareRule]:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            rows = await conn.fetch("SELECT * FROM travel_fare_rules ORDER BY supplement, fare_class")
        return [_from_row(FareRule, r) for r in rows]

    async def search_alternatives(
        self, tenant_id: str, reference: str, limit: int, *, seller: str | None = None
    ) -> list[Flight]:
        """Bookable flights on the same route, closest to the original departure first."""
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            booking = await self._require_booking(conn, reference, seller)
            rows = await conn.fetch(
                """SELECT * FROM travel_flights
                   WHERE origin = $1 AND destination = $2 AND flight_id <> $3
                     AND status <> 'cancelled' AND departs_at > now() AND seats_left >= $4
                   ORDER BY abs(extract(epoch FROM departs_at - $5::timestamptz)), departs_at LIMIT $6""",
                booking.flight.origin,
                booking.flight.destination,
                booking.flight.flight_id,
                len(booking.passengers),
                booking.flight.departs_at,
                limit,
            )
        return [_from_row(Flight, r) for r in rows]

    async def quote_booking(
        self,
        tenant_id: str,
        flight_id: str,
        fare_class: str,
        passengers: tuple[Passenger, ...],
        email: str | None,
        customer_id: str | None,
        *,
        seller: str | None = None,
    ) -> Quote:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            if seller is not None:
                # Booked for a seller's trip: the airline gets names only, never the caller's email (trip rule 9),
                # and the seller's customer ids mean nothing here.
                email, customer_id = None, None
            return await self._quote_booking(conn, flight_id, fare_class, passengers, email, customer_id)

    async def quote_change(
        self, tenant_id: str, reference: str, new_flight_id: str, *, seller: str | None = None
    ) -> Quote:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            await self._require_booking(conn, reference, seller)
            return await self._quote_change(conn, reference, new_flight_id)

    async def quote_cancel(self, tenant_id: str, reference: str, *, seller: str | None = None) -> Quote:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            await self._require_booking(conn, reference, seller)
            return await self._quote_cancel(conn, reference)

    async def execute(
        self,
        tenant_id: str,
        quote: Quote,
        idempotency_key: str,
        *,
        seller: str | None = None,
        seller_reference: str | None = None,
    ) -> Booking:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            # Retries with one key queue on this lock, and the second one finds the first one's record. A new
            # booking has no row to lock yet, which is why this is an advisory lock and not a row lock.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", f"{tenant_id}:{idempotency_key}")
            done = await conn.fetchval(
                "SELECT reference FROM travel_writes WHERE idempotency_key = $1", idempotency_key
            )
            if done:
                return await self._require_booking(conn, done)
            if quote.action == "book":
                return await self._book(conn, tenant_id, quote, idempotency_key, seller, seller_reference)

            await self._require_booking(conn, quote.reference, seller)
            await conn.execute("SELECT 1 FROM travel_bookings WHERE reference = $1 FOR UPDATE", quote.reference)
            old_flight = await conn.fetchval(
                "SELECT flight_id FROM travel_bookings WHERE reference = $1", quote.reference
            )
            await conn.execute(
                "SELECT 1 FROM travel_flights WHERE flight_id = ANY($1::text[]) ORDER BY flight_id FOR UPDATE",
                [f for f in (old_flight, quote.new_flight_id) if f],
            )
            if quote.action == "change":
                current = await self._quote_change(conn, quote.reference, quote.new_flight_id)
            else:
                current = await self._quote_cancel(conn, quote.reference)
            if current != quote:
                raise TravelError("quote_changed", "The price or the booking changed since it was read out.")

            seats = await conn.fetchval(
                "SELECT count(*)::int FROM travel_passengers WHERE reference = $1", quote.reference
            )
            await conn.execute(
                "UPDATE travel_flights SET seats_left = seats_left + $2 WHERE flight_id = $1", old_flight, seats
            )
            if quote.action == "change":
                await conn.execute(
                    "UPDATE travel_flights SET seats_left = seats_left - $2 WHERE flight_id = $1",
                    quote.new_flight_id,
                    seats,
                )
                # What was paid only rises by a fare difference actually charged.
                await conn.execute(
                    """UPDATE travel_bookings
                       SET flight_id = $2, version = version + 1, fare_paid = fare_paid + $3 WHERE reference = $1""",
                    quote.reference,
                    quote.new_flight_id,
                    quote.fare_difference // seats,
                )
            else:
                await conn.execute(
                    "UPDATE travel_bookings SET status = 'cancelled', version = version + 1 WHERE reference = $1",
                    quote.reference,
                )
            await self._record_write(conn, tenant_id, idempotency_key, quote.reference, quote)
            return await self._require_booking(conn, quote.reference)

    async def search_policies(
        self, tenant_id: str, question: str, *, seller: str | None = None, item_kind: str | None = None
    ) -> list[Policy]:
        """This tenant's own policies. With `seller` (the supplier hop), the supplier's grant for that seller and
        `item_kind` is checked first, so the platform reads a supplier's policies only where it sells for it."""
        async with tenant_tx(self._pool, tenant_id) as conn:
            if seller is not None:
                await check_grant(conn, seller, item_kind)
            # OR the words together: spoken questions carry filler that an AND search would trip on.
            rows = await conn.fetch(
                """WITH q AS (
                       SELECT replace(plainto_tsquery('english', $1)::text, '&', '|')::tsquery AS query)
                   SELECT topic, body FROM travel_policies, q
                   WHERE search @@ query ORDER BY ts_rank(search, query) DESC, topic LIMIT 2""",
                question,
            )
        return [_from_row(Policy, r) for r in rows]

    async def void_booking(self, tenant_id: str, reference: str, key_prefix: str, *, seller: str | None = None) -> None:
        """Unwind, free of charge, a flight leg booked moments ago for a package that then failed at commit.

        Allowed only for a confirmed booking whose booking write used a key under `key_prefix` (the failed
        confirmation's `{conversation_id}:{confirmation_id}`), made within the last 30 minutes (BUSINESS trip
        rule 8). The seats go back on sale. Voiding twice is a no-op.
        """
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "flight")
            booking = await self._require_booking(conn, reference, seller)
            if booking.status == "void":
                return
            allowed = await conn.fetchval(
                """SELECT EXISTS (
                       SELECT 1 FROM travel_writes w JOIN travel_bookings b USING (tenant_id, reference)
                       WHERE w.reference = $1 AND w.result->>'action' = 'book' AND starts_with(w.idempotency_key, $2)
                         AND b.status = 'confirmed' AND b.created_at > now() - interval '30 minutes')""",
                reference,
                f"{key_prefix}:",
            )
            if not allowed:
                raise TravelError("void_refused", "Only a booking made moments ago for this package can be voided.")
            await conn.execute("SELECT 1 FROM travel_flights WHERE flight_id = $1 FOR UPDATE", booking.flight.flight_id)
            await conn.execute(
                "UPDATE travel_bookings SET status = 'void', version = version + 1 WHERE reference = $1", reference
            )
            await conn.execute(
                "UPDATE travel_flights SET seats_left = seats_left + $2 WHERE flight_id = $1",
                booking.flight.flight_id,
                len(booking.passengers),
            )

    # --- demo controls, not part of the TravelBackend contract ---

    async def cancel_flight(self, tenant_id: str, flight_id: str, reason: str) -> list[str]:
        """Disrupt a flight. Returns the booking references whose travellers should be called."""
        async with tenant_tx(self._pool, tenant_id) as conn:
            updated = await conn.fetchval(
                """UPDATE travel_flights SET status = 'cancelled', status_reason = $2
                   WHERE flight_id = $1 RETURNING flight_id""",
                flight_id,
                reason,
            )
            if not updated:
                raise TravelError("flight_not_found", f"No flight {flight_id}.")
            rows = await conn.fetch(
                """SELECT reference FROM travel_bookings
                   WHERE flight_id = $1 AND status = 'confirmed' ORDER BY reference""",
                flight_id,
            )
        return [r["reference"] for r in rows]

    async def seed(self, today: date | None = None) -> None:
        """Reset every seed.json tenant's travel data. Dates are relative to today so the demo never goes stale.

        Three passes, each write inside the owning tenant's own transaction (RLS sees one tenant at a time):
        1. wipe each tenant's travel rows (live `conversations` are never touched),
        2. each tenant's own inventory, rules, policies, numbers, supplier list / grants (no direct
           bookings: every reservation is sold by the platform, spec 2026-12-26),
        3. each seller's trips: the supplier reservations first, in each supplier's transaction, then the seller's
           trip pointing at them. The seed is the only code besides tools/suppliers.py that writes to several
           tenants in one run, and it still never opens a query across two of them.
        """
        today = today or datetime.now(UTC).date()
        tenants = json.loads(SEED.read_text())["tenants"]
        for tenant in tenants:
            async with tenant_tx(self._pool, tenant["tenant_id"]) as conn:
                await self._reset_tenant(conn, tenant)
        for tenant in tenants:
            async with tenant_tx(self._pool, tenant["tenant_id"]) as conn:
                await self._seed_tenant(conn, tenant, today)
        for tenant in tenants:
            for trip in tenant.get("trips", []):
                await self._seed_trip(tenant, trip, today)

    async def _reset_tenant(self, conn: asyncpg.Connection, tenant: dict) -> None:
        tid = tenant["tenant_id"]
        await conn.execute(
            """INSERT INTO tenants (tenant_id, name, agent_name, persona, voice, service_fee_per_traveller, kind)
               VALUES ($1, $2, $3, $4, $5, $6, $7)
               ON CONFLICT (tenant_id) DO UPDATE SET name = excluded.name, agent_name = excluded.agent_name,
                   persona = excluded.persona, voice = excluded.voice,
                   service_fee_per_traveller = excluded.service_fee_per_traveller, kind = excluded.kind""",
            tid, tenant["name"], tenant.get("agent_name"), tenant.get("persona"), tenant.get("voice"),
            tenant.get("service_fee_per_traveller", 0), tenant.get("kind", "supplier"),
        )  # fmt: skip
        # Supplier-side records of platform calls: demo ones go with the demo history, live ones stay.
        await conn.execute("DELETE FROM partner_calls WHERE source = 'demo'")
        # Demo call history goes too (spec: the rebuild deletes it); live calls (source 'live') are kept.
        demo = "SELECT conversation_id FROM conversations WHERE source = 'demo'"
        for table in ("tool_calls", "pending_confirmations", "supplier_calls"):
            await conn.execute(f"DELETE FROM {table} WHERE conversation_id IN ({demo})")
        await conn.execute("DELETE FROM conversations WHERE source = 'demo'")
        # Children before parents: trips cascade to their travellers and items, bookings to passengers and
        # travel_writes; then customers, inventory and rules are free to go.
        # travel_item_writes has no FK to the reservations (it spans two tables), so it is cleared by hand.
        # Traveller contacts and their outbox hang off customers (migration 005), so they go first.
        for table in ("traveller_messages", "traveller_contacts", "travel_trips", "travel_item_writes",
                      "travel_hotel_stays", "travel_car_rentals", "travel_bookings", "travel_customers",
                      "travel_flights", "travel_fare_rules", "travel_hotels", "travel_cars", "travel_rate_plans",
                      "travel_policies", "tenant_numbers", "travel_suppliers", "partner_grants"):  # fmt: skip
            await conn.execute(f"DELETE FROM {table}")

    async def _seed_tenant(self, conn: asyncpg.Connection, tenant: dict, today: date) -> None:
        tid = tenant["tenant_id"]
        await conn.executemany(
            "INSERT INTO tenant_numbers (e164, tenant_id) VALUES ($1, $2)",
            [(number, tid) for number in tenant.get("numbers", [])],
        )
        await conn.executemany(
            "INSERT INTO travel_suppliers (tenant_id, supplier_tenant_id, kind) VALUES ($1, $2, $3)",
            [(tid, s["tenant_id"], s["kind"]) for s in tenant.get("suppliers", [])],
        )
        await conn.executemany(
            "INSERT INTO partner_grants (tenant_id, seller_tenant_id, kind) VALUES ($1, $2, $3)",
            [(tid, g["seller"], g["kind"]) for g in tenant.get("grants", [])],
        )
        await conn.executemany(
            """INSERT INTO travel_fare_rules (tenant_id, fare_class, currency, changeable, change_fee, refundable,
                   cancel_fee, free_if_disrupted, baggage, supplement)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)""",
            [
                (tid, r["fare_class"], tenant["currency"], r["changeable"], r["change_fee"], r["refundable"],
                 r["cancel_fee"], r["free_if_disrupted"], r["baggage"], r.get("supplement", 0))
                for r in tenant.get("fare_rules", [])
            ],
        )  # fmt: skip
        await self._seed_flights(conn, tenant, today)
        await conn.executemany(
            """INSERT INTO travel_rate_plans (tenant_id, kind, plan, price_pct, changeable, change_fee, refundable,
                   cancel_fee_units, cutoff_hours, late_cancel_units)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)""",
            [
                (tid, p["kind"], p["plan"], p["price_pct"], p["changeable"], p["change_fee"], p["refundable"],
                 p["cancel_fee_units"], p["cutoff_hours"], p["late_cancel_units"])
                for p in tenant.get("rate_plans", [])
            ],
        )  # fmt: skip
        await conn.executemany(
            """INSERT INTO travel_hotels (tenant_id, hotel_id, name, city, tz, stars, nightly_rate, rooms)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
            [(tid, h["hotel_id"], h["name"], h["city"], h["tz"], h["stars"], h["nightly_rate"], h["rooms"])
             for h in tenant.get("hotels", [])],
        )  # fmt: skip
        await conn.executemany(
            """INSERT INTO travel_cars (tenant_id, car_id, brand, city, tz, category, daily_rate, fleet)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
            [(tid, c["car_id"], c["brand"], c["city"], c["tz"], c["category"], c["daily_rate"], c["fleet"])
             for c in tenant.get("cars", [])],
        )  # fmt: skip
        await conn.executemany(
            "INSERT INTO travel_policies (tenant_id, topic, body) VALUES ($1, $2, $3)",
            [(tid, topic, body) for topic, body in tenant["policies"].items()],
        )

    async def _seed_flights(self, conn: asyncpg.Connection, tenant: dict, today: date) -> None:
        """One flight per schedule entry per day from from_day to to_day. "seats_on" overrides seats on one day;
        "disruptions" start a flight delayed or airline-cancelled, so those calls can be tested without running
        `travel-core cancel-flight` first."""
        tid, airports = tenant["tenant_id"], tenant.get("airports", {})
        disrupted = {(d["number"], d["day"]): d for d in tenant.get("disruptions", [])}
        rows = []
        for s in tenant.get("schedule", []):
            origin, dest = airports[s["origin"]], airports[s["destination"]]
            for day in range(s["from_day"], s["to_day"] + 1):
                on = today + timedelta(days=day)
                departs = datetime.combine(on, time.fromisoformat(s["departs"]), ZoneInfo(origin["tz"]))
                disruption = disrupted.get((s["number"], day), {})
                rows.append((
                    tid, _flight_id(s["number"], on), s["number"], s["origin"], origin["city"], origin["tz"],
                    s["destination"], dest["city"], dest["tz"], departs,
                    departs.astimezone(UTC) + timedelta(minutes=s["minutes"]),
                    s.get("seats_on", {}).get(str(day), s["seats"]), s["fare"],
                    disruption.get("status", "scheduled"), disruption.get("reason"),
                ))  # fmt: skip
        await conn.executemany(
            """INSERT INTO travel_flights (tenant_id, flight_id, flight_number, origin, origin_city, origin_tz,
                   destination, destination_city, destination_tz, departs_at, arrives_at, seats_left, fare,
                   status, status_reason)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)""",
            rows,
        )

    async def _seed_trip(self, seller: dict, trip: dict, today: date) -> None:
        """One seller trip: each item's reservation at its supplier (with the seller's reference, never the email),
        then the trip, its travellers and items in the seller's tenant. Supplier confirmations are derived from the
        trip reference so the voice test script can name them."""
        ref, n = trip["reference"], len(trip["travellers"])
        names = [f"{first} {last}" for first, last in trip["travellers"]]
        cancelled = trip.get("status") == "cancelled"
        supplier_for = {s["kind"]: s["tenant_id"] for s in seller["suppliers"]}
        items = []
        for pos, item in enumerate(trip["items"]):
            kind, supplier = item["kind"], supplier_for[item["kind"]]
            async with tenant_tx(self._pool, supplier) as conn:
                if kind == "flight":
                    confirmation, amount, summary = await self._seed_trip_flight(
                        conn, supplier, seller["tenant_id"], ref, pos, item, trip, today, cancelled
                    )
                elif kind == "hotel":
                    h = await conn.fetchrow("SELECT * FROM travel_hotels WHERE hotel_id = $1", item["hotel_id"])
                    plan = await conn.fetchval(
                        "SELECT price_pct FROM travel_rate_plans WHERE kind = 'hotel' AND plan = $1", item["rate_plan"]
                    )
                    check_in = today + timedelta(days=item["check_in_day"])
                    amount = price_stay(h["nightly_rate"], item["nights"], plan)
                    confirmation = f"{supplier[0].upper()}{ref}{REFERENCE_ALPHABET[pos]}"
                    await conn.execute(
                        """INSERT INTO travel_hotel_stays (tenant_id, confirmation, hotel_id, rate_plan, check_in,
                               nights, guests, amount, status, seller_tenant_id, seller_reference)
                           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)""",
                        supplier, confirmation, h["hotel_id"], item["rate_plan"], check_in, item["nights"], names,
                        amount, "cancelled" if cancelled else "confirmed", seller["tenant_id"], ref,
                    )  # fmt: skip
                    summary = stay_summary(h["hotel_id"], h["name"], h["city"], check_in, item["nights"],
                                           item["rate_plan"], n)  # fmt: skip
                else:
                    c = await conn.fetchrow("SELECT * FROM travel_cars WHERE car_id = $1", item["car_id"])
                    plan = await conn.fetchval(
                        "SELECT price_pct FROM travel_rate_plans WHERE kind = 'car' AND plan = $1", item["rate_plan"]
                    )
                    pickup = today + timedelta(days=item["pickup_day"])
                    back = today + timedelta(days=item["return_day"])
                    amount = price_rental(c["daily_rate"], pickup, back, plan)
                    confirmation = f"{supplier[0].upper()}{ref}{REFERENCE_ALPHABET[pos]}"
                    await conn.execute(
                        """INSERT INTO travel_car_rentals (tenant_id, confirmation, car_id, rate_plan, pickup_date,
                               return_date, driver, amount, status, seller_tenant_id, seller_reference)
                           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)""",
                        supplier, confirmation, c["car_id"], item["rate_plan"], pickup, back, names[0], amount,
                        "cancelled" if cancelled else "confirmed", seller["tenant_id"], ref,
                    )  # fmt: skip
                    summary = rental_summary(c["car_id"], c["brand"], c["category"], c["city"], pickup, back,
                                             item["rate_plan"])  # fmt: skip
            items.append((pos, kind, supplier, confirmation, summary, amount))
        tid = seller["tenant_id"]
        first, last = trip["travellers"][0]
        async with tenant_tx(self._pool, tid) as conn:
            customer_id = await conn.fetchval(
                """INSERT INTO travel_customers (tenant_id, first_name, last_name, email)
                   VALUES ($1, $2, $3, $4) RETURNING customer_id""",
                tid, first, last, trip.get("email"),
            )  # fmt: skip
            await conn.execute(
                """INSERT INTO travel_trips (tenant_id, reference, customer_id, status, service_fee)
                   VALUES ($1, $2, $3, $4, $5)""",
                tid, ref, customer_id, trip.get("status", "confirmed"),
                seller.get("service_fee_per_traveller", 0) * n,
            )  # fmt: skip
            await conn.executemany(
                "INSERT INTO travel_trip_travellers VALUES ($1, $2, $3, $4, $5)",
                [(tid, ref, i, f, la) for i, (f, la) in enumerate(trip["travellers"])],
            )
            await conn.executemany(
                """INSERT INTO travel_trip_items (tenant_id, reference, position, kind, supplier_tenant_id,
                       supplier_confirmation, summary, amount_paid, status)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)""",
                [(tid, ref, pos, kind, supplier, conf, summary, amount, "cancelled" if cancelled else "confirmed")
                 for pos, kind, supplier, conf, summary, amount in items],
            )  # fmt: skip

    async def _seed_trip_flight(self, conn, supplier, seller_id, ref, pos, item, trip, today, cancelled):
        """A trip's flight leg is an ordinary booking at the airline, marked with who sold it. Its customer is the
        lead traveller with no email or phone: suppliers never get contact details (BUSINESS trip rule 9)."""
        flight_id = _flight_id(item["number"], today + timedelta(days=item["day"]))
        flight = _from_row(Flight, await conn.fetchrow("SELECT * FROM travel_flights WHERE flight_id = $1", flight_id))
        supplement = await conn.fetchval(
            "SELECT supplement FROM travel_fare_rules WHERE fare_class = $1", item["fare_class"]
        )
        first, last = trip["travellers"][0]
        customer_id = await conn.fetchval(
            """INSERT INTO travel_customers (tenant_id, first_name, last_name)
               VALUES ($1, $2, $3) RETURNING customer_id""",
            supplier, first, last,
        )  # fmt: skip
        reference = f"S{ref[1:5]}{REFERENCE_ALPHABET[pos]}"
        await conn.execute(
            """INSERT INTO travel_bookings (tenant_id, reference, flight_id, fare_class, fare_paid, customer_id,
                   status, seller_tenant_id, seller_reference)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)""",
            supplier, reference, flight_id, item["fare_class"], flight.fare + supplement, customer_id,
            "cancelled" if cancelled else "confirmed", seller_id, ref,
        )  # fmt: skip
        await conn.executemany(
            "INSERT INTO travel_passengers VALUES ($1, $2, $3, $4, $5)",
            [(supplier, reference, i, f, la) for i, (f, la) in enumerate(trip["travellers"])],
        )
        n = len(trip["travellers"])
        return reference, (flight.fare + supplement) * n, flight_summary(flight, item["fare_class"], n)

    # --- shared by reads and writes, inside the caller's transaction ---

    async def _load_booking(
        self, conn: asyncpg.Connection, reference: str, seller: str | None = None
    ) -> Booking | None:
        """The booking; when a seller asks, only one that seller sold."""
        row = await conn.fetchrow(
            "SELECT * FROM travel_bookings WHERE reference = $1 AND ($2::text IS NULL OR seller_tenant_id = $2)",
            reference,
            seller,
        )
        if row is None:
            return None
        flight = await conn.fetchrow("SELECT * FROM travel_flights WHERE flight_id = $1", row["flight_id"])
        rule = await conn.fetchrow("SELECT * FROM travel_fare_rules WHERE fare_class = $1", row["fare_class"])
        people = await conn.fetch(
            "SELECT first_name, last_name FROM travel_passengers WHERE reference = $1 ORDER BY position", reference
        )
        return Booking(
            reference=row["reference"],
            status=row["status"],
            version=row["version"],
            fare_paid=row["fare_paid"],
            flight=_from_row(Flight, flight),
            fare_rule=_from_row(FareRule, rule),
            passengers=tuple(_from_row(Passenger, p) for p in people),
            customer_id=str(row["customer_id"]) if row["customer_id"] else None,
        )

    async def _require_booking(self, conn: asyncpg.Connection, reference: str, seller: str | None = None) -> Booking:
        booking = await self._load_booking(conn, reference, seller)
        if booking is None:
            raise TravelError("booking_not_found", "That booking no longer exists.")
        return booking

    async def _open_booking(self, conn: asyncpg.Connection, reference: str) -> tuple[Booking, bool]:
        """The booking, if it can still be changed or cancelled, and whether the airline disrupted it."""
        booking = await self._require_booking(conn, reference)
        if booking.status != "confirmed":  # cancelled, or voided when its package failed
            raise TravelError("booking_cancelled", "That booking is already cancelled.")
        disrupted = booking.flight.status == "cancelled"
        if not disrupted and booking.flight.departs_at <= datetime.now(UTC):
            raise TravelError("already_departed", "That flight has already departed.")
        return booking, disrupted and booking.fare_rule.free_if_disrupted

    async def _quote_booking(
        self,
        conn: asyncpg.Connection,
        flight_id: str,
        fare_class: str,
        passengers: tuple[Passenger, ...],
        email: str | None,
        customer_id: str | None,
    ) -> Quote:
        if not 1 <= len(passengers) <= MAX_PASSENGERS:
            raise TravelError("too_many_passengers", f"Bookings take 1 to {MAX_PASSENGERS} passengers.")
        row = await conn.fetchrow("SELECT * FROM travel_flights WHERE flight_id = $1", flight_id)
        flight = _from_row(Flight, row) if row else None
        if flight is None:
            raise TravelError("flight_not_offered", "That flight is not an option. Search the flights again.")
        if (
            flight.status == "cancelled"
            or flight.departs_at <= datetime.now(UTC)
            or flight.seats_left < len(passengers)
        ):
            raise TravelError("flight_unavailable", "That flight is no longer available.")
        rule_row = await conn.fetchrow("SELECT * FROM travel_fare_rules WHERE fare_class = $1", fare_class)
        if rule_row is None:
            classes = ", ".join(r["fare_class"] for r in await conn.fetch("SELECT fare_class FROM travel_fare_rules"))
            raise TravelError("unknown_fare", f"There is no {fare_class} fare. Fares offered: {classes}.")
        if customer_id and not await conn.fetchval(
            "SELECT 1 FROM travel_customers WHERE customer_id = $1::uuid", customer_id
        ):
            raise TravelError("customer_not_found", "That customer record no longer exists.")
        rule = _from_row(FareRule, rule_row)
        return Quote(
            action="book",
            reference=None,
            booking_version=0,
            new_flight_id=flight_id,
            currency=rule.currency,
            fee=0,
            fare_difference=0,
            amount_due=(flight.fare + rule.supplement) * len(passengers),
            refund=0,
            fare_class=rule.fare_class,
            passengers=passengers,
            email=email,
            customer_id=customer_id,
        )

    async def _quote_change(self, conn: asyncpg.Connection, reference: str, new_flight_id: str) -> Quote:
        booking, free = await self._open_booking(conn, reference)
        rule, seats = booking.fare_rule, len(booking.passengers)
        if not rule.changeable and not free:
            raise TravelError("not_changeable", f"The {rule.fare_class} fare does not allow changes.")
        row = await conn.fetchrow("SELECT * FROM travel_flights WHERE flight_id = $1", new_flight_id)
        new = _from_row(Flight, row) if row else None
        same_route = new and (new.origin, new.destination) == (booking.flight.origin, booking.flight.destination)
        if not same_route or new.flight_id == booking.flight.flight_id:
            raise TravelError("flight_not_offered", "That flight is not an option for this booking.")
        if new.status == "cancelled" or new.departs_at <= datetime.now(UTC) or new.seats_left < seats:
            raise TravelError("flight_unavailable", "That flight is no longer available.")
        fee = 0 if free else rule.change_fee * seats
        difference = 0 if free else max(0, new.fare - booking.fare_paid) * seats
        return Quote(
            action="change",
            reference=reference,
            booking_version=booking.version,
            new_flight_id=new_flight_id,
            currency=rule.currency,
            fee=fee,
            fare_difference=difference,
            amount_due=fee + difference,
            refund=0,
        )

    async def _quote_cancel(self, conn: asyncpg.Connection, reference: str) -> Quote:
        booking, free = await self._open_booking(conn, reference)
        rule, seats = booking.fare_rule, len(booking.passengers)
        paid = booking.fare_paid * seats
        # On a non-refundable fare the traveller gets nothing back, so there is no fee to charge either.
        fee = 0 if free or not rule.refundable else min(rule.cancel_fee * seats, paid)
        refund = paid if free else (paid - fee if rule.refundable else 0)
        return Quote(
            action="cancel",
            reference=reference,
            booking_version=booking.version,
            new_flight_id=None,
            currency=rule.currency,
            fee=fee,
            fare_difference=0,
            amount_due=0,
            refund=refund,
        )

    async def _book(
        self,
        conn: asyncpg.Connection,
        tenant_id: str,
        quote: Quote,
        idempotency_key: str,
        seller: str | None = None,
        seller_reference: str | None = None,
    ) -> Booking:
        """Create the booking the caller agreed to. The reference is generated here, never taken from outside."""
        await conn.execute("SELECT 1 FROM travel_flights WHERE flight_id = $1 FOR UPDATE", quote.new_flight_id)
        current = await self._quote_booking(
            conn, quote.new_flight_id, quote.fare_class, quote.passengers, quote.email, quote.customer_id
        )
        if current != quote:
            raise TravelError("quote_changed", "The price or the seats changed since it was read out.")
        seats = len(quote.passengers)
        customer_id = quote.customer_id or await self._customer_for(conn, tenant_id, quote)
        reference = await self._new_reference(conn)
        await conn.execute(
            """INSERT INTO travel_bookings (tenant_id, reference, flight_id, fare_class, fare_paid, customer_id,
                   seller_tenant_id, seller_reference)
               VALUES ($1, $2, $3, $4, $5, $6::uuid, $7, $8)""",
            tenant_id, reference, quote.new_flight_id, quote.fare_class, quote.amount_due // seats, customer_id,
            seller, seller_reference,
        )  # fmt: skip
        await conn.executemany(
            "INSERT INTO travel_passengers VALUES ($1, $2, $3, $4, $5)",
            [(tenant_id, reference, i, p.first_name, p.last_name) for i, p in enumerate(quote.passengers)],
        )
        await conn.execute(
            "UPDATE travel_flights SET seats_left = seats_left - $2 WHERE flight_id = $1", quote.new_flight_id, seats
        )
        await self._record_write(conn, tenant_id, idempotency_key, reference, quote)
        return await self._require_booking(conn, reference)

    async def _customer_for(self, conn: asyncpg.Connection, tenant_id: str, quote: Quote) -> str:
        """The lead passenger is the customer. An email already on file links to that customer."""
        return await customer_for(conn, tenant_id, quote.passengers, quote.email)

    async def _new_reference(self, conn: asyncpg.Connection) -> str:
        while True:
            reference = "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(REFERENCE_LENGTH))
            if not await conn.fetchval("SELECT 1 FROM travel_bookings WHERE reference = $1", reference):
                return reference

    async def _record_write(
        self, conn: asyncpg.Connection, tenant_id: str, idempotency_key: str, reference: str, quote: Quote
    ) -> None:
        """One row per completed write; a retry with the same key returns this booking instead of writing again."""
        await conn.execute(
            "INSERT INTO travel_writes (tenant_id, idempotency_key, reference, result) VALUES ($1, $2, $3, $4)",
            tenant_id,
            idempotency_key,
            reference,
            {
                "action": quote.action,
                "flight_id": quote.new_flight_id,
                "amount_due": quote.amount_due,
                "refund": quote.refund,
                "fee": quote.fee,  # the airline's change/cancel fee: tenant income (BUSINESS money rules)
            },
        )
