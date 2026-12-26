"""Mock hotel and car suppliers (Lumen, Roadway): pricing and the MockStaysMixin backend methods.

Prices are pure functions so the seed loader (mock.seed) and the backend quote the same way. Amounts are INR minor
units; a rate plan's price_pct is applied after multiplying, with integer division (amount * pct // 100), so the seed,
the quotes and the tests agree to the paisa.
"""

import secrets
from dataclasses import fields
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import asyncpg

from ..db import tenant_tx
from .backend import (
    REFERENCE_ALPHABET,
    CarOffer,
    ItemKind,
    ItemQuote,
    RatePlan,
    Reservation,
    StayKind,
    StayOffer,
    TravelError,
)


def rental_days(pickup: date, return_date: date) -> int:
    """Days charged for a rental: return minus pickup, at least one (same-day return is a one-day rental)."""
    return max(1, (return_date - pickup).days)


def price_stay(nightly_rate: int, nights: int, price_pct: int) -> int:
    """Total for one room for the whole stay under a rate plan."""
    return nightly_rate * nights * price_pct // 100


def price_rental(daily_rate: int, pickup: date, return_date: date, price_pct: int) -> int:
    """Total for one car for the whole rental under a rate plan."""
    return daily_rate * rental_days(pickup, return_date) * price_pct // 100


HOTEL_CHECK_IN = time(15)  # local time at the hotel; the 48-hour cutoff counts back from here
CAR_PICKUP = time(10)  # local time at the desk; "after pickup" starts here
MAX_GUESTS_PER_ROOM = 2  # BUSINESS trip rule 7: a party of 3+ needs a second room (refused in this build)
MAX_NIGHTS = 30
VOID_WINDOW_SQL = "interval '30 minutes'"  # BUSINESS trip rule 8
CONFIRMATION_LENGTH = 8  # supplier letter + 7, e.g. L4Q7XKPA

# kind -> (reservation table, inventory table, item id column)
_TABLES = {"hotel": ("travel_hotel_stays", "travel_hotels", "hotel_id"),
           "car": ("travel_car_rentals", "travel_cars", "car_id")}  # fmt: skip


class MockStaysMixin:
    """Hotel (Lumen) and car (Roadway) supplier methods, mixed into MockTravelBackend.

    `tenant_id` is always the supplier. When `seller` is given (only tools/suppliers.py passes it), the first step
    inside the supplier's own transaction is the supplier's consent: its partner_grants row for that seller and kind
    (supplier_not_granted otherwise), and reservations are limited to the ones that seller sold. So both halves of
    the two-sided contract are checked, each in its own tenant, and no query sees two tenants (CONSTRAINTS #2).
    `now` is a parameter only so tests can stand at a chosen moment; callers leave it out.
    """

    _pool: asyncpg.Pool

    async def granted(self, supplier: str, seller: str, kind: ItemKind) -> bool:
        async with tenant_tx(self._pool, supplier) as conn:
            return bool(await conn.fetchval(_GRANT_SQL, seller, kind))

    async def rate_plans(self, tenant_id: str, kind: StayKind, *, seller: str | None = None) -> list[RatePlan]:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, kind)
            return await _rate_plans(conn, kind)

    async def search_hotels(
        self, tenant_id: str, city: str, check_in: date, nights: int, guests: int, *, seller: str | None = None
    ) -> list[StayOffer]:
        """Hotels in the city with a room free every night of the stay, cheapest first, priced per rate plan."""
        _check_guests(guests)
        end = check_in + timedelta(days=nights)
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "hotel")
            plans = await _rate_plans(conn, "hotel")
            rows = await conn.fetch(
                "SELECT * FROM travel_hotels WHERE lower(city) = lower($1) ORDER BY stars, hotel_id", city.strip()
            )
            offers = []
            for h in rows:
                _check_dates("hotel", check_in, end, h["tz"], datetime.now(UTC))
                if await _free(conn, "hotel", h["hotel_id"], check_in, end) > 0:
                    prices = {p.plan: price_stay(h["nightly_rate"], nights, p.price_pct) for p in plans}
                    offers.append(StayOffer(h["hotel_id"], h["name"], h["city"], h["stars"], check_in, nights, prices))
        return offers

    async def search_cars(
        self, tenant_id: str, city: str, pickup: date, return_date: date, *, seller: str | None = None
    ) -> list[CarOffer]:
        """Car categories in the city with a car free every day of the rental, cheapest first."""
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, "car")
            plans = await _rate_plans(conn, "car")
            rows = await conn.fetch(
                "SELECT * FROM travel_cars WHERE lower(city) = lower($1) ORDER BY daily_rate, car_id", city.strip()
            )
            offers = []
            for c in rows:
                _check_dates("car", pickup, return_date, c["tz"], datetime.now(UTC))
                if await _free(conn, "car", c["car_id"], pickup, return_date) > 0:
                    prices = {p.plan: price_rental(c["daily_rate"], pickup, return_date, p.price_pct) for p in plans}
                    offers.append(CarOffer(c["car_id"], c["brand"], c["city"], c["category"], pickup, return_date,
                                           prices))  # fmt: skip
        return offers

    async def get_reservation(
        self, tenant_id: str, kind: StayKind, confirmation: str, *, seller: str | None = None
    ) -> Reservation | None:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, kind)
            row = await _reservation_row(conn, kind, confirmation, seller)
        return _reservation(kind, row) if row else None

    async def quote_item(
        self,
        tenant_id: str,
        kind: StayKind,
        item_id: str,
        rate_plan: str,
        start: date,
        end: date,
        names: tuple[str, ...],
        *,
        seller: str | None = None,
    ) -> ItemQuote:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, kind)
            return await _quote_book(conn, kind, item_id, rate_plan, start, end, tuple(names), datetime.now(UTC))

    async def quote_item_change(
        self,
        tenant_id: str,
        kind: StayKind,
        confirmation: str,
        start: date,
        end: date,
        *,
        item_id: str | None = None,
        rate_plan: str | None = None,
        seller: str | None = None,
        now: datetime | None = None,
    ) -> ItemQuote:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, kind)
            return await _quote_change(conn, kind, confirmation, start, end, item_id, rate_plan, seller,
                                       now or datetime.now(UTC))  # fmt: skip

    async def quote_item_cancel(
        self,
        tenant_id: str,
        kind: StayKind,
        confirmation: str,
        *,
        seller: str | None = None,
        now: datetime | None = None,
    ) -> ItemQuote:
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, kind)
            return await _quote_cancel(conn, kind, confirmation, seller, now or datetime.now(UTC))

    async def execute_item(
        self,
        tenant_id: str,
        quote: ItemQuote,
        idempotency_key: str,
        *,
        seller: str | None = None,
        seller_reference: str | None = None,
    ) -> Reservation:
        """Make the booking, change or cancellation the caller agreed to, if nothing moved since the quote.

        Refuses with sold_out (no room/car left), booking_changed (the reservation changed since), or
        price_changed (anything else in the quote differs). A repeated key returns the first result.
        """
        kind = quote.kind
        table, inventory, id_col = _TABLES[kind]
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, kind)
            # Retries with one key queue on this lock and the second finds the first one's write.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", f"{tenant_id}:{idempotency_key}")
            done = await conn.fetchrow(
                "SELECT kind, confirmation FROM travel_item_writes WHERE idempotency_key = $1", idempotency_key
            )
            if done:
                return _reservation(done["kind"], await _reservation_row(conn, done["kind"], done["confirmation"]))
            now = datetime.now(UTC)
            if quote.action == "book":
                # Lock the hotel/car row so two bookings cannot both take its last room or car.
                await conn.execute(f"SELECT 1 FROM {inventory} WHERE {id_col} = $1 FOR UPDATE", quote.item_id)
                current = await _quote_book(conn, kind, quote.item_id, quote.rate_plan, quote.start, quote.end,
                                            quote.names, now)  # fmt: skip
                if current != quote:
                    raise TravelError("price_changed", "The price changed since it was read out.")
                confirmation = await _new_confirmation(conn, tenant_id, table)
                await _insert(conn, kind, tenant_id, confirmation, quote, idempotency_key, seller, seller_reference)
            else:
                confirmation = quote.confirmation
                row = await conn.fetchrow(f"SELECT * FROM {table} WHERE confirmation = $1 FOR UPDATE", confirmation)
                if row is None or (seller is not None and row["seller_tenant_id"] != seller):
                    raise TravelError("booking_not_found", "That reservation no longer exists.")
                await conn.execute(
                    f"SELECT 1 FROM {inventory} WHERE {id_col} = ANY($1::text[]) ORDER BY {id_col} FOR UPDATE",
                    sorted({row[id_col], quote.item_id}),
                )
                if row["version"] != quote.version:
                    raise TravelError("booking_changed", "That reservation changed since it was read out.")
                if quote.action == "change":
                    current = await _quote_change(conn, kind, confirmation, quote.start, quote.end, quote.item_id,
                                                  quote.rate_plan, seller, now)  # fmt: skip
                else:
                    current = await _quote_cancel(conn, kind, confirmation, seller, now)
                if current != quote:
                    raise TravelError("price_changed", "The price or the terms changed since they were read out.")
                if quote.action == "change":
                    await _apply_change(conn, kind, confirmation, quote)
                else:
                    await conn.execute(
                        f"UPDATE {table} SET status = 'cancelled', version = version + 1 WHERE confirmation = $1",
                        confirmation,
                    )
            await conn.execute(
                """INSERT INTO travel_item_writes (tenant_id, idempotency_key, kind, confirmation, result)
                   VALUES ($1, $2, $3, $4, $5)""",
                tenant_id, idempotency_key, kind, confirmation,
                {"action": quote.action, "amount_due": quote.amount_due, "refund": quote.refund, "fee": quote.fee},
            )  # fmt: skip
            return _reservation(kind, await _reservation_row(conn, kind, confirmation))

    async def void_item(
        self, tenant_id: str, kind: StayKind, confirmation: str, key_prefix: str, *, seller: str | None = None
    ) -> None:
        """Unwind, free of charge, a reservation made moments ago for a package that then failed at commit.

        Allowed only for a confirmed reservation created under `key_prefix` (the failed confirmation's
        `{conversation_id}:{confirmation_id}`) within the last 30 minutes. Voiding twice is a no-op.
        """
        table = _TABLES[kind][0]
        async with tenant_tx(self._pool, tenant_id) as conn:
            await check_grant(conn, seller, kind)
            row = await conn.fetchrow(
                f"""SELECT status, idempotency_key, seller_tenant_id, created_at > now() - {VOID_WINDOW_SQL} AS recent
                    FROM {table} WHERE confirmation = $1 FOR UPDATE""",
                confirmation,
            )
            if row is None or (seller is not None and row["seller_tenant_id"] != seller):
                raise TravelError("booking_not_found", "That reservation no longer exists.")
            if row["status"] == "void":
                return
            if (
                row["status"] != "confirmed"
                or not (row["idempotency_key"] or "").startswith(f"{key_prefix}:")
                or not row["recent"]
            ):
                raise TravelError("void_refused", "Only a reservation made moments ago for this package can be voided.")
            await conn.execute(
                f"UPDATE {table} SET status = 'void', version = version + 1 WHERE confirmation = $1", confirmation
            )


# --- inside the supplier's transaction ---

_GRANT_SQL = "SELECT 1 FROM partner_grants WHERE seller_tenant_id = $1 AND kind = $2"


async def check_grant(conn: asyncpg.Connection, seller: str | None, kind: ItemKind) -> None:
    """The supplier's half of the contract: its own grant row for this seller and kind. No seller = a direct sale."""
    if seller is not None and not await conn.fetchval(_GRANT_SQL, seller, kind):
        raise TravelError("supplier_not_granted", "That supplier does not sell through this agency.")


async def _rate_plans(conn: asyncpg.Connection, kind: StayKind) -> list[RatePlan]:
    rows = await conn.fetch("SELECT * FROM travel_rate_plans WHERE kind = $1 ORDER BY price_pct DESC, plan", kind)
    return [RatePlan(**{f.name: r[f.name] for f in fields(RatePlan)}) for r in rows]


async def _plan(conn: asyncpg.Connection, kind: StayKind, name: str) -> RatePlan:
    plans = await _rate_plans(conn, kind)
    match = next((p for p in plans if p.plan.casefold() == name.strip().casefold()), None)
    if match is None:
        offered = ", ".join(p.plan for p in plans)
        raise TravelError("unknown_rate_plan", f"There is no {name} rate. Rates offered: {offered}.")
    return match


def _check_guests(count: int) -> None:
    if count > MAX_GUESTS_PER_ROOM:
        raise TravelError(
            "too_many_guests",
            f"A room takes at most {MAX_GUESTS_PER_ROOM} guests. For a bigger party, book a room per two guests.",
        )


def _start_at(kind: StayKind, day: date, tz: str) -> datetime:
    """When a stay or rental starts: hotel check-in 15:00, car pickup 10:00, local time at the item."""
    return datetime.combine(day, HOTEL_CHECK_IN if kind == "hotel" else CAR_PICKUP, ZoneInfo(tz))


def _check_dates(kind: StayKind, start: date, end: date, tz: str, now: datetime) -> None:
    if kind == "hotel" and not 1 <= (end - start).days <= MAX_NIGHTS:
        raise TravelError("invalid_dates", f"A stay is 1 to {MAX_NIGHTS} nights; check-out must follow check-in.")
    if kind == "car" and end < start:
        raise TravelError("invalid_dates", "The return date must be on or after the pickup date.")
    if _start_at(kind, start, tz) <= now:
        raise TravelError("invalid_dates", "That start date has already passed. Ask for a future date.")


def _units(kind: StayKind, start: date, end: date) -> list[date]:
    """The nights (hotel) or days (car) a reservation occupies."""
    count = (end - start).days if kind == "hotel" else rental_days(start, end)
    return [start + timedelta(days=i) for i in range(count)]


async def _free(conn: asyncpg.Connection, kind: StayKind, item_id: str, start: date, end: date,
                exclude: str | None = None) -> int:  # fmt: skip
    """Rooms or cars left for every night/day of [start, end): capacity minus the busiest night/day's confirmed
    reservations. `exclude` leaves out the reservation being changed, so it does not compete with itself."""
    if kind == "hotel":
        capacity = await conn.fetchval("SELECT rooms FROM travel_hotels WHERE hotel_id = $1", item_id)
        rows = await conn.fetch(
            """SELECT check_in AS s, check_in + nights AS e FROM travel_hotel_stays
               WHERE hotel_id = $1 AND status = 'confirmed' AND confirmation <> coalesce($4, '')
                 AND check_in < $3 AND check_in + nights > $2""",
            item_id, start, end, exclude,
        )  # fmt: skip
    else:
        capacity = await conn.fetchval("SELECT fleet FROM travel_cars WHERE car_id = $1", item_id)
        end = start + timedelta(days=rental_days(start, end))
        rows = await conn.fetch(
            """SELECT pickup_date AS s, pickup_date + greatest(return_date - pickup_date, 1) AS e
               FROM travel_car_rentals
               WHERE car_id = $1 AND status = 'confirmed' AND confirmation <> coalesce($4, '')
                 AND pickup_date < $3 AND pickup_date + greatest(return_date - pickup_date, 1) > $2""",
            item_id, start, end, exclude,
        )  # fmt: skip
    busiest = max((sum(r["s"] <= day < r["e"] for r in rows) for day in _units("hotel", start, end)), default=0)
    return capacity - busiest


async def _item(conn: asyncpg.Connection, kind: StayKind, item_id: str):
    _, inventory, id_col = _TABLES[kind]
    row = await conn.fetchrow(f"SELECT * FROM {inventory} WHERE {id_col} = $1", item_id)
    if row is None:
        raise TravelError("item_not_offered", "That is not one of the options. Search again.")
    return row


def _price(kind: StayKind, item, start: date, end: date, plan: RatePlan) -> int:
    if kind == "hotel":
        return price_stay(item["nightly_rate"], (end - start).days, plan.price_pct)
    return price_rental(item["daily_rate"], start, end, plan.price_pct)


async def _quote_book(conn, kind: StayKind, item_id: str, rate_plan: str, start: date, end: date,
                      names: tuple[str, ...], now: datetime) -> ItemQuote:  # fmt: skip
    if not names:
        raise TravelError("names_required", "Give the name of every guest, or of the driver.")
    if kind == "hotel":
        _check_guests(len(names))
    item = await _item(conn, kind, item_id)
    _check_dates(kind, start, end, item["tz"], now)
    plan = await _plan(conn, kind, rate_plan)
    if await _free(conn, kind, item_id, start, end) < 1:
        raise TravelError("sold_out", "That one is sold out for those dates.")
    price = _price(kind, item, start, end, plan)
    return ItemQuote("book", kind, None, 0, item_id, plan.plan, start, end, names, price, 0, 0, price)


async def _reservation_row(conn, kind: StayKind, confirmation: str, seller: str | None = None):
    """The reservation, limited to the seller's own when a seller asks (a seller never sees another's)."""
    table = _TABLES[kind][0]
    return await conn.fetchrow(
        f"SELECT * FROM {table} WHERE confirmation = $1 AND ($2::text IS NULL OR seller_tenant_id = $2)",
        confirmation.strip().upper(),
        seller,
    )


def _reservation(kind: StayKind, row) -> Reservation:
    if kind == "hotel":
        start, end, names = row["check_in"], row["check_in"] + timedelta(days=row["nights"]), tuple(row["guests"])
    else:
        start, end, names = row["pickup_date"], row["return_date"], (row["driver"],)
    item_id = row["hotel_id" if kind == "hotel" else "car_id"]
    return Reservation(kind, row["confirmation"], item_id, row["rate_plan"], start, end, names, row["amount"],
                       row["status"], row["version"], row["seller_reference"])  # fmt: skip


async def _open(conn, kind: StayKind, confirmation: str, seller: str | None, now: datetime):
    """The reservation, its item and its rate plan, if it can still be changed or cancelled."""
    row = await _reservation_row(conn, kind, confirmation, seller)
    if row is None:
        raise TravelError("booking_not_found", "That reservation no longer exists.")
    res = _reservation(kind, row)
    if res.status != "confirmed":
        raise TravelError("booking_cancelled", "That reservation is already cancelled.")
    item = await _item(conn, kind, res.item_id)
    if now >= _start_at(kind, res.start, item["tz"]):
        what = "checked in" if kind == "hotel" else "picked up"
        raise TravelError("item_started", f"That has already been {what}, so it cannot be changed or cancelled.")
    return res, item, await _plan(conn, kind, res.rate_plan)


def _inside_cutoff(kind: StayKind, plan: RatePlan, res: Reservation, item, now: datetime) -> bool:
    return plan.cutoff_hours > 0 and now >= _start_at(kind, res.start, item["tz"]) - timedelta(hours=plan.cutoff_hours)


async def _quote_change(conn, kind: StayKind, confirmation: str, start: date, end: date, item_id: str | None,
                        rate_plan: str | None, seller: str | None, now: datetime) -> ItemQuote:  # fmt: skip
    """New dates and/or rate plan for the same hotel; new dates and/or category for a car in the same city."""
    res, item, plan = await _open(conn, kind, confirmation, seller, now)
    if not plan.changeable:
        raise TravelError("not_changeable", f"The {plan.plan} rate does not allow changes.")
    if _inside_cutoff(kind, plan, res, item, now):
        raise TravelError(
            "too_late_to_change", f"The {plan.plan} rate cannot be changed within {plan.cutoff_hours} hours of arrival."
        )
    new_item = item
    if item_id and item_id != res.item_id:
        new_item = await _item(conn, kind, item_id)
        if kind == "hotel" or new_item["city"] != item["city"]:
            raise TravelError(
                "item_not_offered",
                "A change keeps the same hotel, or a car in the same city. Cancel it and book the other one instead.",
            )
    new_plan = await _plan(conn, kind, rate_plan) if rate_plan else plan
    new_id = new_item["hotel_id" if kind == "hotel" else "car_id"]
    if (new_id, new_plan.plan, start, end) == (res.item_id, res.rate_plan, res.start, res.end):
        raise TravelError("nothing_to_change", "That is the reservation as it stands. Ask what should change.")
    _check_dates(kind, start, end, new_item["tz"], now)
    if await _free(conn, kind, new_id, start, end, exclude=res.confirmation) < 1:
        raise TravelError("sold_out", "That is sold out for those dates.")
    new_amount = _price(kind, new_item, start, end, new_plan)
    difference = new_amount - res.amount + plan.change_fee
    return ItemQuote("change", kind, res.confirmation, res.version, new_id, new_plan.plan, start, end, res.names,
                     max(difference, 0), plan.change_fee, max(-difference, 0), new_amount)  # fmt: skip


async def _quote_cancel(conn, kind: StayKind, confirmation: str, seller: str | None, now: datetime) -> ItemQuote:
    res, item, plan = await _open(conn, kind, confirmation, seller, now)
    if not plan.refundable:
        fee, refund = 0, 0  # nothing comes back, so there is nothing to charge either
    else:
        units = len(_units(kind, res.start, res.end))
        charged_units = plan.cancel_fee_units
        if _inside_cutoff(kind, plan, res, item, now):
            if plan.late_cancel_units is None:
                raise TravelError(
                    "too_late_to_cancel", f"The {plan.plan} rate cannot be cancelled this close to the start."
                )
            charged_units = plan.late_cancel_units
        # A night or day costs what was paid for one: the first night of a Flexible stay, one day of a Saver car.
        fee = min(res.amount // units * charged_units, res.amount)
        refund = res.amount - fee
    return ItemQuote("cancel", kind, res.confirmation, res.version, res.item_id, res.rate_plan, res.start, res.end,
                     res.names, 0, fee, refund, 0)  # fmt: skip


async def _new_confirmation(conn: asyncpg.Connection, tenant_id: str, table: str) -> str:
    prefix = tenant_id[0].upper()
    while True:
        code = prefix + "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(CONFIRMATION_LENGTH - 1))
        if not await conn.fetchval(f"SELECT 1 FROM {table} WHERE confirmation = $1", code):
            return code


async def _insert(conn, kind: StayKind, tenant_id: str, confirmation: str, quote: ItemQuote, key: str,
                  seller: str | None, seller_reference: str | None) -> None:  # fmt: skip
    """A new reservation. Suppliers get names and dates only, never the caller's phone or email (trip rule 9)."""
    if kind == "hotel":
        await conn.execute(
            """INSERT INTO travel_hotel_stays (tenant_id, confirmation, hotel_id, rate_plan, check_in, nights, guests,
                   amount, idempotency_key, seller_tenant_id, seller_reference)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)""",
            tenant_id, confirmation, quote.item_id, quote.rate_plan, quote.start, (quote.end - quote.start).days,
            list(quote.names), quote.new_amount, key, seller, seller_reference,
        )  # fmt: skip
    else:
        await conn.execute(
            """INSERT INTO travel_car_rentals (tenant_id, confirmation, car_id, rate_plan, pickup_date, return_date,
                   driver, amount, idempotency_key, seller_tenant_id, seller_reference)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)""",
            tenant_id, confirmation, quote.item_id, quote.rate_plan, quote.start, quote.end, quote.names[0],
            quote.new_amount, key, seller, seller_reference,
        )  # fmt: skip


async def _apply_change(conn, kind: StayKind, confirmation: str, quote: ItemQuote) -> None:
    if kind == "hotel":
        await conn.execute(
            """UPDATE travel_hotel_stays SET hotel_id = $2, rate_plan = $3, check_in = $4, nights = $5, amount = $6,
                   version = version + 1 WHERE confirmation = $1""",
            confirmation, quote.item_id, quote.rate_plan, quote.start, (quote.end - quote.start).days,
            quote.new_amount,
        )  # fmt: skip
    else:
        await conn.execute(
            """UPDATE travel_car_rentals SET car_id = $2, rate_plan = $3, pickup_date = $4, return_date = $5,
                   amount = $6, version = version + 1 WHERE confirmation = $1""",
            confirmation, quote.item_id, quote.rate_plan, quote.start, quote.end, quote.new_amount,
        )  # fmt: skip
