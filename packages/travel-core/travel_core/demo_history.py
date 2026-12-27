"""Sixty days of made-up call history for the console: on the platform (Dora's calls, trips) and on each supplier.

Run by `travel-core seed --history` after the travel data has been reset. The console would otherwise open on empty
charts until real calls come in. Every write happens inside the owning tenant's own transaction (one tenant per
query, CONSTRAINTS #2): the platform's rows first, then each supplier's side of the same stories. Every row is
findable and removable by clear(), run in each tenant:
  platform   customers     email ends in @demo.example
             trips         reference matches DEMO_TRIP_PATTERN ("D0" + 4: real references never contain a 0)
             conversations source = 'demo' (call_turns cascade; tool_calls, pending_confirmations, supplier_calls
                           are deleted first)
  suppliers  reservations  confirmation / reference starts "DEMO-" (Skyline bookings, Lumen stays, Roadway rentals),
                           with their travel_writes / travel_item_writes
             flights       numbers SK900-SK999 (seed.json never uses them), zero seats so no live search offers them
             partner_calls source = 'demo'

Nothing here is a real person, number or booking. Deterministic per seed.
"""

import json
import random
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import asyncpg

from . import billing
from .calls import COST_PER_MINUTE_USD
from .db import tenant_tx
from .tools.text import local_time, money
from .travel.mock import REFERENCE_ALPHABET, SEED
from .travel.stays import price_rental, price_stay
from .travel.trips import rental_summary, stay_summary

TENANT_ID = "platform"
AIRLINE = "skyline"  # whose routes and fares the stories use (read from seed.json, never from its tables)
HOTELS = "lumen"
CARS = "roadway"
SUPPLIERS = (AIRLINE, HOTELS, CARS)
DEMO_FLIGHT_PATTERN = "^SK9[0-9]{2}$"
TZ = ZoneInfo("Asia/Kolkata")
DAYS_BACK = 60
FUTURE_DAYS = range(1, 21)
DEMO_TRIP_PATTERN = "^D0[A-Z0-9]{4}$"
SERVICE_FEE = 99900  # the platform's per-traveller fee (seed.json); demo trips have one traveller

FIRST = [
    "Aarav",
    "Diya",
    "Ishaan",
    "Meera",
    "Kabir",
    "Ananya",
    "Vihaan",
    "Saanvi",
    "Arjun",
    "Kiara",
    "Reyansh",
    "Myra",
    "Advait",
    "Tara",
    "Neel",
    "Ira",
    "Dev",
    "Nisha",
    "Rahul",
    "Pooja",
    "Farhan",
    "Leela",
    "Omar",
    "Priya",
    "Siddharth",
    "Aditi",
    "Karan",
    "Riya",
    "Manav",
    "Sneha",
    "Yash",
    "Fatima",
    "Joseph",
    "Anjali",
]
LAST = [
    "Mehta",
    "Iyer",
    "Reddy",
    "Nair",
    "Kapoor",
    "Desai",
    "Banerjee",
    "Gupta",
    "Joshi",
    "Menon",
    "Pillai",
    "Chopra",
    "Rao",
    "Kulkarni",
    "Shetty",
    "Bose",
    "Malhotra",
    "Ahmed",
    "Fernandes",
    "Das",
    "Verma",
    "Bhat",
]
# (origin, destination, minutes, base fare in paise, flights a day)
ROUTES = [
    ("JFK", "CDG", 445, 4100000, 2),
    ("CDG", "JFK", 500, 4250000, 1),
    ("CDG", "FCO", 125, 950000, 3),
    ("FCO", "CDG", 125, 920000, 2),
    ("FCO", "JFK", 560, 4450000, 2),
    ("JFK", "FCO", 540, 4600000, 1),
    # Nagpur ⇄ Bangkok through Delhi: the feeders carry three a day, the long legs two (seed.json SK4xx).
    ("NAG", "DEL", 110, 520000, 3),
    ("DEL", "BKK", 260, 2100000, 2),
    ("BKK", "DEL", 275, 2180000, 2),
    ("DEL", "NAG", 110, 540000, 3),
]
HOURS = [6, 7, 9, 11, 14, 17, 19, 21]
INTENTS = [("status", 30), ("new_booking", 22), ("change", 18), ("policy", 12), ("cancel", 10), ("other", 8)]
OUTCOMES = {
    "new_booking": [("booked", 56), ("answered", 18), ("transferred", 10), ("abandoned", 14), ("failed", 2)],
    "change": [("changed", 62), ("answered", 12), ("transferred", 14), ("abandoned", 10), ("failed", 2)],
    "cancel": [("cancelled", 68), ("answered", 10), ("transferred", 12), ("abandoned", 9), ("failed", 1)],
    "status": [("answered", 84), ("transferred", 5), ("abandoned", 10), ("failed", 1)],
    "policy": [("answered", 80), ("transferred", 9), ("abandoned", 10), ("failed", 1)],
    "other": [("answered", 38), ("transferred", 42), ("abandoned", 18), ("failed", 2)],
}
# Calls per hour of day (IST): quiet nights, a late-morning peak and an evening peak.
HOUR_WEIGHT = [1, 0.5, 0.3, 0.3, 0.4, 1, 2, 4, 6, 8, 9, 9, 8, 7, 6, 6, 6, 7, 8, 9, 8, 6, 4, 2]
REDACTED_NAME = {"first_name": "[redacted]", "last_name": "[redacted]"}


def _w(rng: random.Random, pairs):
    return rng.choices([p[0] for p in pairs], weights=[p[1] for p in pairs])[0]


async def clear(conn: asyncpg.Connection) -> None:
    """Remove demo rows from the tenant of `conn`'s transaction (platform or supplier: RLS shows each only its own,
    so the statements for the other kind find nothing). Seeded trips, reservations and live calls stay."""
    # Supplier side: DEMO- reservations (passengers and travel_writes cascade from bookings), then the demo flights.
    await conn.execute("DELETE FROM travel_item_writes WHERE confirmation LIKE 'DEMO-%'")
    await conn.execute("DELETE FROM travel_hotel_stays WHERE confirmation LIKE 'DEMO-%'")
    await conn.execute("DELETE FROM travel_car_rentals WHERE confirmation LIKE 'DEMO-%'")
    await conn.execute("DELETE FROM travel_bookings WHERE reference LIKE 'DEMO-%'")
    await conn.execute(
        """DELETE FROM travel_flights f WHERE flight_number ~ $1
           AND NOT EXISTS (SELECT 1 FROM travel_bookings b WHERE b.flight_id = f.flight_id)""",
        DEMO_FLIGHT_PATTERN,
    )
    await conn.execute("DELETE FROM partner_calls WHERE source = 'demo'")
    demo = "SELECT conversation_id FROM conversations WHERE source = 'demo'"
    await conn.execute(f"DELETE FROM tool_calls WHERE conversation_id IN ({demo})")
    await conn.execute(f"DELETE FROM pending_confirmations WHERE conversation_id IN ({demo})")
    await conn.execute(f"DELETE FROM supplier_calls WHERE conversation_id IN ({demo})")
    await conn.execute("DELETE FROM conversations WHERE source = 'demo'")
    customers = "SELECT customer_id FROM travel_customers WHERE email LIKE '%@demo.example'"
    # Also trips the live agent made for a demo customer, or the customers could not be removed.
    await conn.execute(
        f"DELETE FROM travel_trips WHERE reference ~ $1 OR customer_id IN ({customers})", DEMO_TRIP_PATTERN
    )
    await conn.execute(f"DELETE FROM travel_bookings WHERE customer_id IN ({customers})")
    # Contacts and their outbox reference customers (migration 005): children first.
    await conn.execute(f"DELETE FROM traveller_messages WHERE customer_id IN ({customers})")
    await conn.execute(f"DELETE FROM traveller_contacts WHERE customer_id IN ({customers})")
    await conn.execute(f"DELETE FROM travel_customers WHERE customer_id IN ({customers})")


async def generate(pool: asyncpg.Pool, seed: int | None = None) -> dict:
    """Clear old demo rows and write new ones. Returns counts."""
    rng = random.Random(seed if seed is not None else int(datetime.now(TZ).strftime("%Y%m%d")))
    tenants = {t["tenant_id"]: t for t in json.loads(SEED.read_text())["tenants"]}
    async with tenant_tx(pool, TENANT_ID) as conn:
        await clear(conn)
        history = _History(conn, rng, tenants[TENANT_ID], tenants[AIRLINE], tenants[HOTELS], tenants[CARS])
        stats = await history.write()
    # Then each supplier's side of the same stories, in that supplier's own transaction.
    for supplier in SUPPLIERS:
        async with tenant_tx(pool, supplier) as conn:
            await clear(conn)
            await history.write_supplier(conn, supplier)
    return stats


class _History:
    def __init__(self, conn: asyncpg.Connection, rng: random.Random, tenant: dict, airline: dict, hotels: dict,
                 cars: dict):  # fmt: skip
        self.conn, self.rng, self.tenant = conn, rng, tenant
        self.airports = airline["airports"]
        self.currency = tenant["currency"]
        self.fares = {r["fare_class"]: r for r in airline["fare_rules"]}
        self.hotels = {h["city"]: h for h in hotels["hotels"] if h["stars"] == 4}  # one 4-star per city
        self.cars = {c["city"]: c for c in cars["cars"] if c["category"] == "Economy"}  # one economy car per city
        # Each supplier's side of the stories, kept in memory and written after the platform's rows:
        # supplier -> confirmation -> reservation (mutated by changes and cancellations), and partner call rows.
        self.res: dict[str, dict[str, dict]] = {s: {} for s in SUPPLIERS}
        self.partner: dict[str, list[tuple]] = {s: [] for s in SUPPLIERS}
        self.now = datetime.now(TZ)
        self.today = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        self.flights: list[dict] = []
        self.refs: set[str] = set()
        self.stats = {"customers": 0, "trips": 0, "calls": 0, "turns": 0, "tools": 0}

    async def write(self) -> dict:
        customers = await self._customers()
        self._flights()
        by_customer: dict[str, list[tuple[dict, dict]]] = {c["customer_id"]: [] for c in customers}
        # Trips bought through other channels (web, app), so not every trip traces to a call.
        for cu in customers:
            for _ in range(self.rng.randint(0, 2)):
                created = self.now - timedelta(days=self.rng.uniform(1, DAYS_BACK + 5), hours=self.rng.uniform(0, 12))
                if f := self._flight_after(created, min_h=24):
                    by_customer[cu["customer_id"]].append((await self._book(cu, f, created), f))
        for d in range(-DAYS_BACK + 1, 1):
            await self._day(self.today + timedelta(days=d), d, customers, by_customer)
        return self.stats

    async def _customers(self) -> list[dict]:
        names = self.rng.sample([(f, la) for f in FIRST for la in LAST], 64)
        rows = []
        for first, last in names:
            row = await self.conn.fetchrow(
                """INSERT INTO travel_customers (tenant_id, first_name, last_name, email, phone)
                   VALUES ($1, $2, $3, $4, $5) RETURNING customer_id, first_name, last_name, phone""",
                TENANT_ID, first, last, f"{first.lower()}.{last.lower()}@demo.example",
                f"+9110000{self.rng.randint(10000, 99999)}",
            )  # fmt: skip
            rows.append({**row, "customer_id": str(row["customer_id"])})
        self.stats["customers"] = len(rows)
        return rows

    def _flights(self) -> None:
        """Made-up departures on the airline's routes, in memory only: a demo trip item just describes one."""
        for d in [*range(-DAYS_BACK - 7, 0), *FUTURE_DAYS]:
            day = self.today + timedelta(days=d)
            for idx, (o, de, minutes, fare, per_day) in enumerate(ROUTES):
                for k in range(per_day):
                    number = f"SK{900 + idx * 10 + k}"
                    departs = day.replace(hour=HOURS[(k * 3 + idx) % len(HOURS)],
                                          minute=self.rng.choice([0, 10, 15, 30, 45, 50])).astimezone(
                        ZoneInfo(self.airports[o]["tz"]))  # fmt: skip
                    self.flights.append({
                        "flight_id": f"{number}-{departs:%m%d}", "flight_number": number, "origin": o,
                        "destination": de, "departs_at": departs, "minutes": minutes,
                        "fare": int(fare * self.rng.uniform(0.85, 1.35) / 100) * 100,
                    })  # fmt: skip

    def _flight_after(self, t: datetime, route: tuple[str, str] | None = None, min_h: int = 12) -> dict | None:
        pool = [f for f in self.flights if t + timedelta(hours=min_h) < f["departs_at"] < t + timedelta(days=21)
                and (route is None or (f["origin"], f["destination"]) == route)]  # fmt: skip
        return self.rng.choice(pool) if pool else None

    def _reference(self) -> str:
        while True:
            ref = "D0" + "".join(self.rng.choice(REFERENCE_ALPHABET) for _ in range(4))
            if ref not in self.refs:
                self.refs.add(ref)
                return ref

    def _flight_summary(self, flight: dict, fare_class: str) -> dict:
        o, de = self.airports[flight["origin"]], self.airports[flight["destination"]]
        return {"flight_id": flight["flight_id"], "flight_number": flight["flight_number"], "from": o["city"],
                "to": de["city"], "departs": local_time(flight["departs_at"], o["tz"]),
                "departs_at": flight["departs_at"].astimezone(UTC).isoformat(), "fare": fare_class,
                "travellers": 1}  # fmt: skip

    async def _book(self, cu: dict, flight: dict, created: datetime) -> dict:
        """A one-traveller trip: the flight, a hotel at the destination about half the time and a car about a third
        of the time. Each item is also remembered as the supplier's reservation (written by write_supplier)."""
        fare_class = self.rng.choice(list(self.fares))
        ref = self._reference()
        name = f"{cu['first_name']} {cu['last_name']}"
        fare_paid = flight["fare"] + self.fares[fare_class]["supplement"]
        items = [("flight", AIRLINE, self._flight_summary(flight, fare_class), fare_paid)]
        res = [{"kind": "flight", "flight": flight, "fare_class": fare_class, "amount": fare_paid}]
        city = self.airports[flight["destination"]]["city"]
        start = flight["departs_at"].date()
        if city in self.hotels and self.rng.random() < 0.5:
            hotel, nights = self.hotels[city], self.rng.randint(2, 6)
            plan = self.rng.choice([("Flexible", 100), ("Non-refundable", 85)])
            amount = price_stay(hotel["nightly_rate"], nights, plan[1])
            items.append(("hotel", HOTELS, stay_summary(hotel["hotel_id"], hotel["name"], city, start, nights,
                                                        plan[0], 1), amount))  # fmt: skip
            res.append({"kind": "hotel", "hotel_id": hotel["hotel_id"], "rate_plan": plan[0], "check_in": start,
                        "nights": nights, "amount": amount})  # fmt: skip
        if city in self.cars and self.rng.random() < 0.35:
            car, days = self.cars[city], self.rng.randint(2, 5)
            plan = self.rng.choice([("Flexible", 100), ("Saver", 90)])
            back = start + timedelta(days=days)
            amount = price_rental(car["daily_rate"], start, back, plan[1])
            items.append(("car", CARS, rental_summary(car["car_id"], car["brand"], car["category"], city, start, back,
                                                      plan[0]), amount))  # fmt: skip
            res.append({"kind": "car", "car_id": car["car_id"], "rate_plan": plan[0], "pickup": start,
                        "return": back, "amount": amount})  # fmt: skip
        await self.conn.execute(
            """INSERT INTO travel_trips (tenant_id, reference, customer_id, service_fee, created_at)
               VALUES ($1, $2, $3::uuid, $4, $5)""",
            TENANT_ID, ref, cu["customer_id"], SERVICE_FEE, created,
        )  # fmt: skip
        await self.conn.execute(
            "INSERT INTO travel_trip_travellers VALUES ($1, $2, 0, $3, $4)",
            TENANT_ID, ref, cu["first_name"], cu["last_name"],
        )  # fmt: skip
        await self.conn.executemany(
            """INSERT INTO travel_trip_items (tenant_id, reference, position, kind, supplier_tenant_id,
                   supplier_confirmation, summary, amount_paid) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
            [(TENANT_ID, ref, i, kind, supplier, f"DEMO-{ref}{i}", summary, amount)
             for i, (kind, supplier, summary, amount) in enumerate(items)],
        )  # fmt: skip
        confirmations = {}
        for i, (r, (_, supplier, _, _)) in enumerate(zip(res, items, strict=True)):
            conf = f"DEMO-{ref}{i}"
            self.res[supplier][conf] = {**r, "confirmation": conf, "seller_reference": ref, "name": name,
                                        "created": created, "status": "confirmed", "writes": []}  # fmt: skip
            confirmations[supplier] = conf
        self.stats["trips"] += 1
        total = sum(amount for *_, amount in items) + SERVICE_FEE
        return {"reference": ref, "fare_class": fare_class, "status": "confirmed", "items": items, "total": total,
                "fare_paid": fare_paid, "confirmations": confirmations, "name": name}  # fmt: skip

    async def _day(self, day: datetime, d: int, customers: list[dict], by_customer: dict) -> None:
        rng = self.rng
        growth = 0.7 + 0.3 * (d + DAYS_BACK) / DAYS_BACK  # adoption grows over the window
        n_calls = int(rng.gauss(30 if day.weekday() >= 5 else 44, 5) * growth)
        for _ in range(max(n_calls, 5)):
            start = day + timedelta(hours=rng.choices(range(24), weights=HOUR_WEIGHT)[0],
                                    minutes=rng.uniform(0, 59), seconds=rng.uniform(0, 59))  # fmt: skip
            if start > self.now - timedelta(minutes=6):
                continue
            intent, direction = _w(rng, INTENTS), rng.choices(["inbound", "browser", "outbound"], [78, 15, 7])[0]
            outcome = _w(rng, OUTCOMES[intent])
            if direction == "outbound":  # disruption calls: the agent rings the traveller
                intent, outcome = "change", rng.choice(["changed", "changed", "changed", "transferred", "abandoned"])
            known = rng.random() < 0.8 or outcome in ("booked", "changed", "cancelled")
            cu = rng.choice(customers) if known else None
            booking = flight = new_flight = None
            if intent == "new_booking" and cu:
                flight = self._flight_after(start)
            elif intent in ("change", "cancel", "status", "policy") and cu:
                live = [(b, f) for b, f in by_customer[cu["customer_id"]]
                        if f["departs_at"] > start and b["status"] == "confirmed"]  # fmt: skip
                if not live and (f := self._flight_after(start - timedelta(days=rng.uniform(3, 20)), min_h=96)):
                    if f["departs_at"] > start:  # a trip bought earlier on the web, so the story holds
                        b = await self._book(cu, f, start - timedelta(days=rng.uniform(1, 15)))
                        by_customer[cu["customer_id"]].append((b, f))
                        live = [(b, f)]
                if live:
                    booking, flight = rng.choice(live)
            if outcome in ("booked", "changed", "cancelled") and not (flight and cu):
                outcome = "answered"
            if outcome == "changed":
                new_flight = self._flight_after(flight["departs_at"] - timedelta(hours=11),
                                                (flight["origin"], flight["destination"]))  # fmt: skip
                if not new_flight or new_flight["flight_id"] == flight["flight_id"]:
                    outcome = "answered"
            # Writes happen for real in the platform's rows, as the commit tools would have done.
            if outcome == "booked":
                booking = await self._book(cu, flight, start + timedelta(seconds=90))
                by_customer[cu["customer_id"]].append((booking, flight))
            elif outcome == "changed":  # the flight item moves to another departure on the same route
                await self.conn.execute(
                    """UPDATE travel_trip_items SET summary = $3, status = 'changed'
                       WHERE reference = $1 AND position = $2""",
                    booking["reference"], 0, self._flight_summary(new_flight, booking["fare_class"]),
                )  # fmt: skip
                await self.conn.execute(
                    "UPDATE travel_trips SET version = version + 1 WHERE reference = $1", booking["reference"]
                )
                # The airline moves its booking too (the demo change costs nothing, as the transcript says).
                leg = self.res[AIRLINE][booking["confirmations"][AIRLINE]]
                leg.setdefault("first_flight", leg["flight"])
                leg["flight"] = new_flight
                leg["writes"].append(("change", 0, 0, 0, start))
            elif outcome == "cancelled":
                # The airline's and hotel's own rules decide what comes back; the service fee is kept.
                rule = self.fares[booking["fare_class"]]
                kept = 0 if rule["refundable"] else booking["fare_paid"]
                if rule["refundable"]:
                    kept = min(rule["cancel_fee"], booking["fare_paid"])
                await self.conn.execute(
                    """UPDATE travel_trip_items SET status = 'cancelled',
                           amount_paid = CASE WHEN position = 0 THEN $2 ELSE amount_paid END
                       WHERE reference = $1""",
                    booking["reference"], kept,
                )  # fmt: skip
                await self.conn.execute(
                    "UPDATE travel_trips SET status = 'cancelled', version = version + 1 WHERE reference = $1",
                    booking["reference"],
                )
                booking["status"] = "cancelled"
                # Each supplier cancels its reservation and records what it gave back, matching what the platform
                # recorded per item: the airline refunds by its fare rule, the other items are kept (amount_paid).
                for supplier, conf in booking["confirmations"].items():
                    r = self.res[supplier][conf]
                    keep = kept if supplier == AIRLINE else r["amount"]
                    r["status"] = "cancelled"
                    r["writes"].append(("cancel", 0, r["amount"] - keep, keep, start))
            await self._call(start, d, direction, intent, outcome, cu, booking, flight, new_flight)

    async def _call(self, start, d, direction, intent, outcome, cu, booking, flight, new_flight) -> None:
        rng = self.rng
        turns, tools = _transcript(rng, self.tenant, self.airports, self.currency, intent, outcome, cu, booking,
                                   flight, new_flight)  # fmt: skip
        p50 = int(rng.gauss(900 - 130 * (d + DAYS_BACK) / DAYS_BACK, 120))  # latency tuning shows as a trend
        offset, turn_rows = 0, []
        for seq, (role, text) in enumerate(turns):
            latency = max(380, int(rng.gauss(p50, 160))) if role == "agent" and seq else None
            # speech time (~75 ms a character) plus the pause before the turn (caller thinking, reading a ref)
            offset += (latency or 0) + int(len(text) * rng.uniform(65, 85)) + int(rng.uniform(1200, 4200))
            turn_rows.append((seq, role, text, offset, latency))
        seconds = (
            offset / 1000
            + rng.uniform(2, 8)
            + 2.5 * len(tools)
            + (rng.uniform(20, 60) if outcome == "transferred" else 0)
        )
        cid = uuid.UUID(int=rng.getrandbits(128))
        ref = booking["reference"] if booking else ""
        number = flight["flight_number"] if flight else ""
        items = len(booking["items"]) if booking else 0
        summary = {
            "booked": f"Booked trip {ref}: {items} item{'s' if items != 1 else ''}",
            "changed": f"Changed item 1 of trip {ref}",
            "cancelled": f"Cancelled the whole trip {ref}",
            "answered": {"status": f"Flight status given for {number or 'a flight'}",
                         "policy": "Policy question answered", "new_booking": "Quoted a trip, no booking made",
                         "other": "Question answered", "change": "Change not confirmed by the caller",
                         "cancel": "Cancellation not confirmed by the caller"}[intent],
            "transferred": "Transferred: caller asked for a person",
            "abandoned": "Caller hung up before resolution",
            "failed": "Call dropped by a system error",
        }[outcome]  # fmt: skip
        await self.conn.execute(
            """INSERT INTO conversations (tenant_id, conversation_id, direction, outcome, started_at, call_sid,
                   caller_masked, customer_id, booking_reference, intent, ended_at, latency_p50_ms, latency_p95_ms,
                   barge_ins, cost_usd, sentiment, summary, source)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8::uuid, $9, $10, $11, $12, $13, $14, $15, $16, $17, 'demo')""",
            TENANT_ID, cid, direction, outcome, start, "CA" + uuid.UUID(int=rng.getrandbits(128)).hex,
            f"+91 ••••• {cu['phone'][-5:] if cu else f'{rng.randint(0, 99999):05d}'}",
            cu["customer_id"] if cu and outcome != "abandoned" else None,
            booking["reference"] if booking and outcome not in ("abandoned", "failed") else None,
            intent, start + timedelta(seconds=seconds), p50, int(p50 * rng.uniform(1.45, 2.1)),
            rng.choices([0, 1, 2, 3], weights=[55, 28, 12, 5])[0], round(seconds / 60 * COST_PER_MINUTE_USD, 4),
            {"transferred": -1, "abandoned": 0, "failed": -1}.get(outcome, 1 if rng.random() < 0.7 else 0), summary,
        )  # fmt: skip
        await self.conn.executemany(
            """INSERT INTO call_turns (tenant_id, conversation_id, seq, role, text, offset_ms, latency_ms)
               VALUES ($1, $2, $3, $4, $5, $6, $7)""",
            [(TENANT_ID, cid, *r) for r in turn_rows],
        )
        tool_rows = []
        for after, name, args, status, result in tools:
            # `after` is the index of the turn that follows the tool: it runs just after the caller's request.
            at = turn_rows[max(0, min(after, len(turn_rows)) - 1)][3] + 120
            ms = int(rng.gauss({"search_flights": 240, "prepare_trip": 420, "commit_booking": 520}.get(name, 130), 40))
            if status == "ok" and rng.random() < 0.025:
                status = result = "tool_failed"
            tool_rows.append((TENANT_ID, cid, name, args, status, max(ms, 40), at, result))
        await self.conn.executemany(
            """INSERT INTO tool_calls (tenant_id, conversation_id, name, args, status, duration_ms, offset_ms,
                   result_summary) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
            tool_rows,
        )
        if outcome in ("booked", "changed", "cancelled"):  # the two-step write trail (CONSTRAINTS #7)
            await self._confirmation(cid, start, outcome, booking)
        await self._hops(cid, start, seconds, intent, outcome, booking, [(r[2], r[4], r[6]) for r in tool_rows])
        self.stats["calls"] += 1
        self.stats["turns"] += len(turn_rows)
        self.stats["tools"] += len(tool_rows)

    async def _hops(self, cid, start, seconds, intent, outcome, booking, tools) -> None:
        """What Dora did at each supplier on this call, as the live hop would have recorded it: supplier_calls audit
        rows in the platform (now), and one partner call row per touched supplier (written by write_supplier),
        billed by billing.minute_shares when a write went through there."""
        items = [s for _, s, *_ in booking["items"]] if booking else []
        wrote = outcome in ("booked", "changed", "cancelled")
        per_tool = {
            "search_flights": [(AIRLINE, "search")], "search_hotels": [(HOTELS, "search")],
            "search_cars": [(CARS, "search")], "get_flight_status": [(AIRLINE, "status")],
            "get_fare_rules": [(AIRLINE, "read")], "search_rebooking_options": [(AIRLINE, "search")],
            "prepare_change": [(AIRLINE, "quote")], "commit_change": [(AIRLINE, "change")] if wrote else [],
            "prepare_trip": [(s, "quote") for s in items],
            "commit_booking": [(s, "book") for s in items] if wrote else [],
            "prepare_cancellation": [(s, "quote") for s in items],
            "cancel_booking": [(s, "cancel") for s in items] if wrote else [],
        }  # fmt: skip
        touched: dict[str, set[str]] = {}
        audit = []
        for name, status, at_ms in tools:
            for supplier, action in per_tool.get(name, []):
                ok = status == "ok" or action in billing.BILLABLE_ACTIONS  # the story says the write went through
                audit.append((TENANT_ID, cid, supplier, action, "ok" if ok else status,
                              start + timedelta(milliseconds=at_ms)))  # fmt: skip
                if ok:
                    touched.setdefault(supplier, set()).add(action)
        await self.conn.executemany(
            """INSERT INTO supplier_calls (tenant_id, conversation_id, supplier_tenant_id, action, status, at)
               VALUES ($1, $2, $3, $4, $5, $6)""",
            audit,
        )
        written = [s for s, actions in touched.items() if billing.is_billable(actions)]
        shares = billing.minute_shares(seconds, written)
        names = [booking["name"]] if booking else []
        for supplier, actions in touched.items():
            conf = booking["confirmations"].get(supplier) if booking else None
            self.partner[supplier].append((
                cid, start, start + timedelta(seconds=seconds), outcome, intent, sorted(actions),
                [conf] if conf else [], names, supplier in shares, shares.get(supplier, 0),
            ))  # fmt: skip

    async def write_supplier(self, conn: asyncpg.Connection, supplier: str) -> None:
        """This supplier's side of the demo stories, inside its own transaction: its reservations (and, for the
        airline, the made-up SK9xx flights they sit on), the writes that changed or cancelled them, and its partner
        call rows. Customers are not created: suppliers never get the caller's details (BUSINESS trip rule 9)."""
        res = list(self.res[supplier].values())
        if supplier == AIRLINE:
            flights = {r["flight"]["flight_id"]: r["flight"] for r in res}
            for r in res:  # a changed booking's original flight still existed
                flights.update({f["flight_id"]: f for f in [r.get("first_flight")] if f})
            await conn.executemany(
                """INSERT INTO travel_flights (tenant_id, flight_id, flight_number, origin, origin_city, origin_tz,
                       destination, destination_city, destination_tz, departs_at, arrives_at, seats_left, fare)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 0, $12) ON CONFLICT DO NOTHING""",
                [(AIRLINE, f["flight_id"], f["flight_number"], f["origin"], self.airports[f["origin"]]["city"],
                  self.airports[f["origin"]]["tz"], f["destination"], self.airports[f["destination"]]["city"],
                  self.airports[f["destination"]]["tz"], f["departs_at"],
                  f["departs_at"] + timedelta(minutes=f["minutes"]), f["fare"]) for f in flights.values()],
            )  # fmt: skip
            await conn.executemany(
                """INSERT INTO travel_bookings (tenant_id, reference, flight_id, fare_class, fare_paid, status,
                       seller_tenant_id, seller_reference, created_at, version)
                   VALUES ($1, $2, $3, $4, $5, $6, 'platform', $7, $8, $9)""",
                [(AIRLINE, r["confirmation"], r["flight"]["flight_id"], r["fare_class"], r["amount"], r["status"],
                  r["seller_reference"], r["created"], 1 + len(r["writes"])) for r in res],
            )  # fmt: skip
            await conn.executemany(
                "INSERT INTO travel_passengers VALUES ($1, $2, 0, $3, $4)",
                [(AIRLINE, r["confirmation"], *r["name"].split(" ", 1)) for r in res],
            )
            await conn.executemany(
                """INSERT INTO travel_writes (tenant_id, idempotency_key, reference, result, created_at)
                   VALUES ($1, $2, $3, $4, $5)""",
                [(AIRLINE, f"demo:{r['confirmation']}:{i}", r["confirmation"],
                  {"action": action, "flight_id": r["flight"]["flight_id"], "amount_due": due, "refund": refund,
                   "fee": fee}, at)
                 for r in res for i, (action, due, refund, fee, at) in enumerate(r["writes"])],
            )  # fmt: skip
        elif supplier == HOTELS:
            await conn.executemany(
                """INSERT INTO travel_hotel_stays (tenant_id, confirmation, hotel_id, rate_plan, check_in, nights,
                       guests, amount, status, version, seller_tenant_id, seller_reference, created_at)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, 'platform', $11, $12)""",
                [(HOTELS, r["confirmation"], r["hotel_id"], r["rate_plan"], r["check_in"], r["nights"], [r["name"]],
                  r["amount"], r["status"], 1 + len(r["writes"]), r["seller_reference"], r["created"]) for r in res],
            )  # fmt: skip
        else:
            await conn.executemany(
                """INSERT INTO travel_car_rentals (tenant_id, confirmation, car_id, rate_plan, pickup_date,
                       return_date, driver, amount, status, version, seller_tenant_id, seller_reference, created_at)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, 'platform', $11, $12)""",
                [(CARS, r["confirmation"], r["car_id"], r["rate_plan"], r["pickup"], r["return"], r["name"],
                  r["amount"], r["status"], 1 + len(r["writes"]), r["seller_reference"], r["created"]) for r in res],
            )  # fmt: skip
        if supplier != AIRLINE:
            await conn.executemany(
                """INSERT INTO travel_item_writes (tenant_id, idempotency_key, kind, confirmation, result, created_at)
                   VALUES ($1, $2, $3, $4, $5, $6)""",
                [(supplier, f"demo:{r['confirmation']}:{i}", r["kind"], r["confirmation"],
                  {"action": action, "amount_due": due, "refund": refund, "fee": fee}, at)
                 for r in res for i, (action, due, refund, fee, at) in enumerate(r["writes"])],
            )  # fmt: skip
        await conn.executemany(
            """INSERT INTO partner_calls (tenant_id, conversation_id, seller_tenant_id, started_at, ended_at, outcome,
                   intent, actions, confirmations, travellers, billable, minute_charge, source)
               VALUES ($1, $2, 'platform', $3, $4, $5, $6, $7, $8, $9, $10, $11, 'demo')""",
            [(supplier, *row) for row in self.partner[supplier]],
        )

    async def _confirmation(self, cid, start, outcome, booking) -> None:
        """The committed pending confirmation the live gateway would have left, in the trip payload shapes."""
        action = {"booked": "book", "changed": "change", "cancelled": "cancel"}[outcome]
        ref = booking["reference"]
        if action == "book":
            payload = {"trip": {"reference": ref, "adding": False, "service_fee": SERVICE_FEE,
                                "items": [{"kind": k, "supplier": s, "summary": sm, "amount": a}
                                          for k, s, sm, a in booking["items"]]}}  # fmt: skip
            result = {"done": True, "trip": {"reference": ref}, "charged": money(booking["total"], self.currency)}
        else:
            payload = {"trip_item" if action == "change" else "trip_cancel": {"reference": ref}}
            result = {"done": True, "trip": {"reference": ref}}
        await self.conn.execute(
            """INSERT INTO pending_confirmations (tenant_id, conversation_id, confirmation_id, action, payload, status,
                   result, expires_at, created_at) VALUES ($1, $2, $3, $4, $5, 'committed', $6, $7, $8)""",
            TENANT_ID, cid, uuid.UUID(int=self.rng.getrandbits(128)).hex[:8], action, payload, result,
            start + timedelta(minutes=11), start + timedelta(seconds=60),
        )  # fmt: skip


def _transcript(rng, tenant, airports, currency, intent, outcome, cu, booking, flight, new_flight):
    """Caller and agent turns plus the tools the agent ran, in the shape the live gateway records them."""
    turns: list[tuple[str, str]] = []
    tools: list[tuple[int, str, dict, str, str]] = []
    agent = tenant["agent_name"]

    def a(text):
        turns.append(("agent", text))

    def u(text):
        turns.append(("caller", text))

    def tool(name, args, result, status="ok"):
        tools.append((len(turns), name, args, status, result))

    def city(code):
        return airports[code]["city"]

    def when(f):
        return f["departs_at"].astimezone(TZ).strftime("%A %-d %B at %H:%M")

    full_name = f"{cu['first_name']} {cu['last_name']}" if cu else "Rohan Mehta"
    spelled = " ".join(booking["reference"]) if booking else "K 7 P 2 Q X"
    a(f"Hi, I'm {agent}, your travel assistant. How can I help with your trip?")
    if intent == "new_booking":
        route = f"{city(flight['origin'])} to {city(flight['destination'])}" if flight else "New York to Paris"
        u(f"Hi, I'd like to book a flight from {route}.")
        tool("search_flights", {"origin": flight["origin"] if flight else "JFK",
                                "destination": flight["destination"] if flight else "CDG",
                                "departure_date": None, "passengers": 1},
             f"{rng.randint(2, 3)} flights")  # fmt: skip
        price = money(flight["fare"], currency) if flight else money(4100000, currency)
        a(
            f"I have flight {flight['flight_number'] if flight else 'SK900'} on {when(flight) if flight else 'Friday'} "
            f"from {price} on our Basic fare. Would that work?"
        )
        if outcome == "booked":
            u("Yes, that one.")
            a("Great. May I have the first and last name of everyone travelling?")
            u(f"Just me, {full_name}.")
            total = money(booking["total"], currency)
            hotel = next((sm for k, _, sm, _ in booking["items"] if k == "hotel"), None)
            if hotel:
                tool("search_hotels", {"city": hotel["city"], "check_in": hotel["check_in"], "nights": hotel["nights"],
                                       "guests": 1}, "3 hotels")  # fmt: skip
                a(f"Would you like a hotel in {hotel['city']} too? {hotel['name']} has a room.")
                u(f"Yes, {hotel['nights']} nights on the {hotel['rate_plan']} rate.")
            car = next((sm for k, _, sm, _ in booking["items"] if k == "car"), None)
            if car:
                tool("search_cars", {"city": car["city"], "pickup_date": car["pickup_date"],
                                     "return_date": car["return_date"]}, "3 cars")  # fmt: skip
                a(f"Do you need a car in {car['city']}? Roadway has an {car['category'].lower()} car for those days.")
                u(f"Yes please, the {car['rate_plan']} rate.")
            tool(
                "prepare_trip",
                {
                    "flights": [{"flight_id": flight["flight_id"], "fare_class": booking["fare_class"]}],
                    "hotels": [{"offer_id": f"lumen:{hotel['hotel_id']}", "rate_plan": hotel["rate_plan"]}]
                    if hotel else [],
                    "cars": [{"offer_id": f"roadway:{car['car_id']}", "rate_plan": car["rate_plan"]}] if car else [],
                    "travellers": "[redacted]",
                    "email": "[redacted]",
                },
                f"quote {total}",
            )  # fmt: skip
            stay = f", {hotel['nights']} nights at {hotel['name']}" if hotel else ""
            stay += f", an {car['category'].lower()} car in {car['city']}" if car else ""
            a(
                f"To confirm: {full_name} on {flight['flight_number']}, {route}, {when(flight)}, "
                f"{booking['fare_class']} fare{stay}, plus our 999 rupee service fee: {total} in total. "
                "Shall I book it?"
            )
            u("Yes, go ahead.")
            tool("commit_booking", {"confirmation_id": "c0nf1rm"}, "done")
            a(f"Done. Your trip reference is {spelled}. A payment link is on its way.")
            u("Thank you!")
            a("Have a good trip.")
        elif outcome == "transferred":
            u("Actually, I need to book for a group of nine with a wheelchair.")
            tool("request_human", {"reason": "Group booking with assistance", "summary": "Group of nine"}, "ok")
            a("Group bookings with assistance go to our travel desk. Connecting you now.")
        elif outcome in ("abandoned", "failed"):
            u("Hmm, let me check with my family first.")
        else:
            if flight and rng.random() < 0.5:  # a quote-only call that also asks about a hotel (Lumen: mentioned)
                dest = city(flight["destination"])
                u(f"And a hotel in {dest} for three nights?")
                tool("search_hotels", {"city": dest, "check_in": flight["departs_at"].date().isoformat(), "nights": 3,
                                       "guests": 1}, "3 hotels")  # fmt: skip
                a(f"Lumen has a four-star room in {dest} on the Flexible rate.")
            if flight and rng.random() < 0.35:  # ... or a car (Roadway: mentioned, not billed)
                dest = city(flight["destination"])
                day = flight["departs_at"].date()
                u(f"Could I also get a car in {dest}?")
                tool("search_cars", {"city": dest, "pickup_date": day.isoformat(),
                                     "return_date": (day + timedelta(days=3)).isoformat()}, "3 cars")  # fmt: skip
                a(f"Roadway has cars in {dest} from the day you land.")
            u("That's a bit pricey. I'll think about it.")
            a("No problem. Morning flights on that route are often cheaper.")
    elif intent in ("change", "cancel", "status", "policy"):
        u(
            {
                "change": "I need to move my flight to a later one.",
                "cancel": "I want to cancel my booking please.",
                "status": "Is my flight on time?",
                "policy": "How much checked baggage do I get?",
            }[intent]
        )
        a("I can help with that. What's your trip reference and your full name?")
        u(f"{spelled}, and it's {full_name}.")
        found = booking is not None and outcome != "failed"
        tool(
            "find_booking",
            {"reference": "[redacted]", **REDACTED_NAME},
            "verified" if found else "not_verified",
            "ok" if found else ("tool_failed" if outcome == "failed" else "not_verified"),
        )
        if not found:
            a("I couldn't find a booking with that reference and name. Could you read the reference again?")
            u("I don't have it with me right now.")
            a("No problem, you can call back any time with the reference from your confirmation.")
        elif intent == "status":
            tool("get_flight_status", {"flight_number": "", "departure_date": None, "item": 1}, "ok")
            a(f"Flight {flight['flight_number']} on {when(flight)} is on schedule.")
            u("Great, thanks.")
        elif intent == "policy":
            tool("get_fare_rules", {"item": 1}, "ok")
            a(f"Your {booking['fare_class']} fare includes an 8 kilo cabin bag and checked baggage as per the fare.")
            u("Got it.")
        elif outcome == "changed" and new_flight:
            tool("search_rebooking_options", {"item": 1}, "2 options")
            a(f"I can move you to flight {new_flight['flight_number']} on {when(new_flight)}. Shall I check the cost?")
            u("Yes please.")
            tool("prepare_change", {"flight_id": new_flight["flight_id"], "item": 1}, f"quote {money(0, currency)}")
            a(
                f"To confirm: move {spelled} to {new_flight['flight_number']} on {when(new_flight)}. "
                "Say yes to change it."
            )
            u("Yes.")
            tool("commit_change", {"confirmation_id": "c0nf1rm"}, "done")
            a("Done. Your new itinerary is on its way.")
        elif outcome == "cancelled":
            tool("prepare_cancellation", {"item": None}, f"quote {money(booking['fare_paid'], currency)}")
            a(f"To confirm: cancel the whole trip {spelled}. Each part refunds by its own rules and our service fee "
              "is kept. Say yes to cancel.")  # fmt: skip
            u("Yes, cancel it.")
            tool("cancel_booking", {"confirmation_id": "c0nf1rm"}, "done")
            a("Your trip is cancelled. The refund note is on its way.")
        elif outcome == "transferred":
            u("This is the third time I'm calling about this. I want to speak to a person.")
            tool("request_human", {"reason": "Repeat caller asked for a person", "summary": "Booking issue"}, "ok")
            a("I understand. Connecting you to our travel desk now.")
        else:
            a("Is there anything else I can help with?")
            u("No, that's all.")
    else:
        u("I need help with a visa letter for my trip.")
        if outcome == "transferred":
            tool("request_human", {"reason": "Visa letter", "summary": "Needs a visa support letter"}, "ok")
            a("Visa letters are handled by our documents team. Let me connect you.")
        else:
            tool("lookup_policy", {"question": "visa letter"}, "0 policies")
            a("You can download a travel letter from Manage Booking on our website after check-in opens.")
            u("Okay, thank you.")
    return turns, tools
