# Multi-tenant Trip Packages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One call to Harborline Travel books, changes or cancels a New York → Paris → Rome → New York trip made of
Skyline flights, Lumen hotels and Roadway cars, each reservation living in its supplier's own tenant, all in INR,
with a ₹999-per-traveller seller service fee.

**Architecture:** A new migration adds hotel/car inventory and reservations (supplier side), trips (seller side),
the two-sided supplier contract and the hop audit. `MockTravelBackend` gains hotel/car methods and an optional
`seller=` argument that makes every supplier-side method check the supplier's own grant inside its own transaction.
A new `SupplierHop` in the tool gateway is the only code that passes a tenant id other than the call's own. New trip
tools live in a `TripTools` mixin on `Conversation`, reusing the existing `_hold` / `_commit` consent guard.

**Tech Stack:** Python 3.12, asyncpg, Postgres RLS, pydantic tool schemas, pytest (real throwaway Postgres),
FastAPI console with vanilla-JS views. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-25-multi-tenant-trip-packages-design.md`

## Global Constraints

- All money is INR, stored in **minor units (paise)** like today (`₹999` = `99900`), formatted by `tools.text.money`.
- Tenants: `harborline` (seller, number `+15708322674`, agent Theo), `skyline` (flights, agent Maya, no number),
  `lumen` (hotels, agent Lena, no number), `roadway` (cars, agent Rio, no number). Grants: harborline → skyline
  (flight), lumen (hotel), roadway (car).
- RLS policies are **not** changed. Every new tenant-owned table has `tenant_id` and gets the existing
  `tenant_isolation` policy + `FORCE ROW LEVEL SECURITY` + grants to `travel_app` (same loop as 002_unified.sql).
- Only `travel_core/tools/suppliers.py` may pass a tenant id other than `self.tenant.tenant_id` to the backend.
  Supplier ids come only from the seller's `travel_suppliers` rows, never from tool arguments.
- Suppliers receive traveller first/last names, dates, the chosen offer, and the seller trip reference. Never phone or
  email: supplier-side bookings are made with `email=None`.
- Service fee: `99900` per traveller, once per new trip; not on changes or added items; non-refundable except when
  the trip is cancelled because Skyline cancelled a leg; never charged when a package is voided. Stored per seller
  (`tenants.service_fee_per_traveller`, 0 = none). Skyline direct sales: no fee.
- Rate plans (pin these values):

  | kind | plan | price % | changeable | change fee | refundable | cancel fee before cutoff | cutoff (h before start) | cancel after cutoff, before start |
  |---|---|---|---|---|---|---|---|---|
  | hotel | Flexible | 100 | yes | 0 | yes | 0 | 48 | first night |
  | hotel | Non-refundable | 85 | no | – | no (refund 0) | – | – | – |
  | car | Flexible | 100 | yes | 0 | yes | 0 | 0 (pickup) | refused |
  | car | Saver | 90 | yes | 200000 | yes | one day | 0 (pickup) | refused |

  After check-in / pickup every change and cancel is refused (`item_started`, offer a person). Hotel check-in is
  15:00 local, car pickup 10:00 local. Hotel price = nightly × nights × pct/100; car price = daily × days × pct/100
  (days = return_date − pickup_date, minimum 1). Rounding: integer division after multiplying (`amount * pct // 100`).
  Hotels: max 2 guests per room; 3+ → `TravelError("too_many_guests", ...)`.
- Skyline fare rules: Basic (not changeable, not refundable, supplement 0), Standard (change fee 400000, cancel fee
  700000, supplement 0), Flex (change fee 0, cancel fee 200000, supplement 900000). All `free_if_disrupted = true`.
- Void after a failed package: free, only for a reservation made under the same `{conversation_id}:{confirmation_id}`
  key prefix, within 30 minutes of its creation.
- Commits carry **no AI attribution trailer** (CONSTRAINTS #13). Model attribution goes in docs only.
- Test command for every task: `uv run pytest -q` (whole workspace); lint `uv run ruff check .`.

## Review Focus

1. **A model passing a supplier tenant id or another tenant's offer id in tool arguments** → refused; the hop only
   ever uses `travel_suppliers` rows. Test in Task 5 (`test_offer_ids_from_another_call_are_refused`).
2. **A retry of `commit_booking` after a timeout mid-package** (some items done) → resumes, no duplicate
   reservation, one trip. Test in Task 6 (`test_commit_trip_retry_resumes_without_duplicates`).
3. **Dates spanning DST / a stay crossing month end** (e.g. check-in 29 Jan, 5 nights) → nights and availability
   counted per local night, no off-by-one. Test in Task 3 (`test_stay_across_month_end_counts_each_night`).
4. **The last room/car taken between quote and commit** → that item refuses, earlier items voided, no seller trip,
   agent told which item. Test in Task 6 (`test_sold_out_item_voids_earlier_items`).
5. **Verifying with a supplier's confirmation number instead of the trip reference** → not verified (only trip
   reference + traveller full name works at the seller). Test in Task 6 (`test_supplier_confirmation_does_not_verify`).

---

## File Structure

**Create**
- `packages/travel-core/travel_core/migrations/003_trips.sql` — all new tables, columns, RLS loop.
- `packages/travel-core/travel_core/travel/stays.py` — `MockStaysMixin`: hotel/car search, quotes, execute, void,
  grant check (mixed into `MockTravelBackend`).
- `packages/travel-core/travel_core/travel/trips.py` — `TripStore`: seller-side trips, items, travellers, suppliers,
  service fee setting.
- `packages/travel-core/travel_core/tools/suppliers.py` — `SupplierHop`: grant-checked calls into supplier tenants,
  `supplier_calls` audit.
- `packages/travel-core/travel_core/tools/trip_tools.py` — `TripTools` mixin: the new/changed trip tool methods.
- `packages/travel-core/tests/test_stays.py`, `test_trips.py`, `test_suppliers.py`, `test_trip_tools.py`,
  `test_trip_changes.py`, `test_schema_rls.py`.

**Modify**
- `travel/backend.py` (dataclasses + protocol), `travel/mock.py` (seed loader, `seller=` grant checks, Skyline
  booking seller fields), `travel/seed.json` (rebuilt), `tools/definitions.py`, `tools/gateway.py` (mixin, trip
  verification, commit dispatch), `voice/settings.py` (prompt + keyterms), `demo_history.py`, `cli.py` (default
  tenant), `testing.py` (`call` fixture → harborline, new `skyline_call`), existing tests (refit to new seed),
  `tests/test_seed_scenarios.py`, console `admin_api.py` + `admin_static/js/views/{calls,business}.js`,
  `.env.example`, docs (CONSTRAINTS, BUSINESS, DECISIONS, ARCHITECTURE, FLOW, HANDOVER, CHECKLIST, ROLLBACK,
  E2E-VOICE-SCENARIOS, FEATURE file).

---

## Tasks

### Task 1: Owner decisions in docs + migration 003

**Files:**
- Create: `packages/travel-core/travel_core/migrations/003_trips.sql`
- Create: `packages/travel-core/tests/test_schema_rls.py`
- Modify: `docs/CONSTRAINTS.md` (#2 amendment, verbatim from the spec's "Proposed CONSTRAINTS #2 amendment"),
  `docs/BUSINESS.md` (rules 1–10 from the spec's "Business rules", owner decision 2026-12-25), `docs/DECISIONS.md`
  (supplier hop, INR, service fee, delete-and-rebuild seed; model Claude Opus 5.5), `docs/ROLLBACK.md` (revert to
  commit `5ba06a4`, drop the 003 tables, re-seed), `.env.example` (`ADMIN_TENANT_ID=harborline`).

**Interfaces:**
- Produces tables (all with `tenant_id text NOT NULL`, RLS as in Global Constraints):
  - `travel_suppliers (tenant_id, supplier_tenant_id, kind CHECK IN ('flight','hotel','car'), PK (tenant_id, supplier_tenant_id, kind))`
  - `partner_grants (tenant_id, seller_tenant_id, kind, PK (tenant_id, seller_tenant_id, kind))`
  - `supplier_calls (tenant_id, conversation_id uuid, supplier_tenant_id, action text, status text, at timestamptz DEFAULT now())`
  - `travel_rate_plans (tenant_id, kind, plan, price_pct, changeable, change_fee, refundable, cancel_fee_units, cutoff_hours, late_cancel_units NULL, PK (tenant_id, kind, plan))` (`*_units` = nights or days charged)
  - `travel_hotels (tenant_id, hotel_id, name, city, tz, stars 1–5, nightly_rate, rooms, PK (tenant_id, hotel_id))`
  - `travel_cars (tenant_id, car_id, brand, city, tz, category, daily_rate, fleet, PK (tenant_id, car_id))`
  - `travel_hotel_stays (tenant_id, confirmation, hotel_id, rate_plan, check_in date, nights, guests text[], amount, status confirmed|cancelled|void, version, idempotency_key UNIQUE per tenant, seller_tenant_id, seller_reference, created_at, PK (tenant_id, confirmation))`
  - `travel_car_rentals (tenant_id, confirmation, car_id, rate_plan, pickup_date, return_date, driver text, amount, status, version, idempotency_key, seller_tenant_id, seller_reference, created_at, PK (tenant_id, confirmation))`
  - `travel_trips (tenant_id, reference, customer_id uuid, status confirmed|partly_cancelled|cancelled, version, service_fee, service_fee_refunded bool DEFAULT false, idempotency_key, created_at, PK (tenant_id, reference))`
  - `travel_trip_travellers (tenant_id, reference, position, first_name, last_name, PK (tenant_id, reference, position), FK → travel_trips ON DELETE CASCADE)`
  - `travel_trip_items (tenant_id, reference, position, kind, supplier_tenant_id, supplier_confirmation, summary jsonb, amount_paid, status confirmed|changed|cancelled, PK (tenant_id, reference, position), FK → travel_trips ON DELETE CASCADE)`
- Columns: `travel_bookings.seller_tenant_id text NULL`, `travel_bookings.seller_reference text NULL`,
  `tenants.service_fee_per_traveller integer NOT NULL DEFAULT 0 CHECK (>= 0)`.
- Void needs `travel_bookings.status` to allow `'void'`: replace its CHECK with `IN ('confirmed','cancelled','void')`.

- [ ] **Step 1: Write the failing tests** in `test_schema_rls.py`:

```python
NEW_TABLES = ["travel_suppliers", "partner_grants", "supplier_calls", "travel_rate_plans", "travel_hotels",
              "travel_cars", "travel_hotel_stays", "travel_car_rentals", "travel_trips",
              "travel_trip_travellers", "travel_trip_items"]

async def test_new_tables_force_rls(pool):
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                                "WHERE relname = ANY($1)", NEW_TABLES)
    assert {r["relname"] for r in rows} == set(NEW_TABLES)
    assert all(r["relrowsecurity"] and r["relforcerowsecurity"] for r in rows)

async def test_a_tenant_cannot_read_another_tenants_hotels(backend, pool):
    async with tenant_tx(pool, "harborline") as conn:
        assert await conn.fetchval("SELECT count(*) FROM travel_hotels") == 0
    async with tenant_tx(pool, "lumen") as conn:
        assert await conn.fetchval("SELECT count(*) FROM travel_hotels") == 6
```

(The second test passes only after Task 2's seed; mark it `@pytest.mark.xfail(strict=True, reason="seed in Task 2")`
now and remove the mark in Task 2.)

- [ ] **Step 2: Run** `uv run pytest packages/travel-core/tests/test_schema_rls.py -q` — Expected: FAIL (tables missing).
- [ ] **Step 3: Write `003_trips.sql`** with the tables/columns above and the RLS loop copied from 002 over the new table list.
- [ ] **Step 4: Run** the same command — Expected: `1 passed, 1 xfailed`. Then `uv run travel-core migrate` twice on a dev DB — Expected: `applied: 003_trips.sql`, then `applied: nothing new`.
- [ ] **Step 5: Update the docs listed above** (CONSTRAINTS #2 text verbatim from spec; BUSINESS rules 1–10; DECISIONS entry dated 2026-12-25, model Claude Opus 5.5; ROLLBACK; `.env.example`).
- [ ] **Step 6: Commit** — `git add` the migration, test and docs; `git commit -m "feat: schema for multi-tenant trips; record owner decisions"`

---

### Task 2: Rebuild seed.json and the seed loader; refit existing tests

**Files:**
- Modify: `travel/seed.json`, `travel/mock.py` (`seed`, `_seed_tenant`, new `_seed_trips`), `testing.py`,
  every existing test under `packages/travel-core/tests/`, `apps/voice-gateway/tests/`, `apps/console/tests/` that
  names old seed data, `tests/test_schema_rls.py` (drop the xfail).

**Interfaces:**
- seed.json shape per tenant (new keys optional; existing keys keep their meaning):
  - `"service_fee_per_traveller": 99900` (harborline only)
  - `"suppliers": [{"tenant_id": "skyline", "kind": "flight"}, ...]` (seller) / `"grants": [{"seller": "harborline", "kind": "hotel"}]` (supplier)
  - `"schedule": [{"number": "SK101", "origin": "JFK", "destination": "CDG", "departs": "09:00", "minutes": 445, "fare": 4400000, "seats": 9, "from_day": 1, "to_day": 60}]` → one flight per day, id `"{number}-{MMDD}"`
  - `"disruptions": [{"number": "SK205", "day": 9, "status": "cancelled", "reason": "..."}]`
  - `"rate_plans"`, `"hotels"`, `"cars"` as the Task 1 columns
  - Skyline `"bookings"` reference flights as `{"number": "SK101", "day": 12}` instead of `"key"`
  - Seller `"trips": [{"reference", "travellers": [[first, last]], "email", "items": [{"kind": "flight", "number", "day", "fare_class"} | {"kind": "hotel", "hotel_id", "check_in_day", "nights", "rate_plan"} | {"kind": "car", "car_id", "pickup_day", "return_day", "rate_plan"}], "status"?}]`
- `MockTravelBackend.seed(today: date | None = None) -> None` — same signature. Deletes every tenant's travel rows
  (all 001–003 travel tables, `tenant_numbers`, suppliers/grants) for each tenant in seed.json, then seeds suppliers'
  inventory first, then seller trips (supplier rows written in each supplier's `tenant_tx`, seller rows in the
  seller's). Live `conversations` are never deleted. Prices for seeded items are computed with the Task 3 pricing
  helpers (import them; implement `price_stay`/`price_rental` here if Task 3 is not done — they are pure functions).
- `testing.py` fixtures: `call` = inbound **harborline** call; new `skyline_call` = inbound skyline call (direct
  sales, used by refitted flight tests).

**Seed content** (copy values exactly from the spec's "Tenants" and "Seed catalogue" tables): flight numbers
JFK→CDG SK101/SK103/SK105 (09:00/17:30/22:15, fares 4400000/4150000/3850000, 445 min), CDG→FCO SK201/SK203/SK205
(07:10/12:40/18:55, 980000/1120000/890000, 125 min), FCO→JFK SK301/SK303/SK305 (10:15/13:30/16:45,
4750000/4500000/4300000, 560 min); seats vary 2–9 with SK105 on day 22 = 2 seats. Airports JFK (New York,
America/New_York), CDG (Paris, Europe/Paris), FCO (Rome, Europe/Rome). Hotels/cars ids: `PAR-3`, `PAR-4`, `PAR-5`,
`ROM-3`, `ROM-4`, `ROM-5`; cars `PAR-ECO`, `PAR-MID`, `PAR-SUV`, `ROM-ECO`, `ROM-MID`, `ROM-SUV`, brand
"Roadway". Seeded Skyline direct bookings re-create today's flight scenarios on the new routes (Flex change, Basic no
change, Standard cancel with fee, airline-cancelled SK205, departed, already cancelled). Seeded Harborline trips —
one per spec scenario, references fixed so docs/tests can name them:

| Ref | Scenario |
|---|---|
| `HTR4F7` | Flexible PAR-4 stay, check-in day 20 → date change allowed |
| `HNR8K2` | Non-refundable ROM-4 stay → change refused, cancel refund 0 |
| `HSV3C9` | Saver PAR-MID car → cancel costs one day (560000 × 90 % = 504000) |
| `HDX6P4` | contains SK205 day 9 leg (airline-cancelled) → free rebook/full refund, fee refunded if whole trip cancelled |
| `HLT2N5` | Flexible ROM-3 stay, check-in day 1 (inside 48 h) → change refused, cancel = first night |
| `HCX9M3` | already cancelled trip |

Policies per tenant as listed in the spec. Every name fictional.

- [ ] **Step 1: Write the failing test** (append to `tests/test_seed_scenarios.py`, replacing its old Skyline-domestic tests):

```python
async def test_seed_builds_four_tenants_with_trip_inventory(backend, pool):
    counts = {}
    for tid, table in [("skyline", "travel_flights"), ("lumen", "travel_hotels"), ("roadway", "travel_cars"),
                       ("harborline", "travel_trips")]:
        async with tenant_tx(pool, tid) as conn:
            counts[tid] = await conn.fetchval(f"SELECT count(*) FROM {table}")
    assert counts["skyline"] >= 9 * 60   # daily schedule + the past flights the departed scenario needs
    assert (counts["lumen"], counts["roadway"], counts["harborline"]) == (6, 6, 6)

async def test_harborline_owns_the_real_number(backend, pool):
    assert await resolve_tenant(pool, "+15708322674") == "harborline"

async def test_seeded_trip_items_point_at_supplier_rows(backend, pool):
    async with tenant_tx(pool, "harborline") as conn:
        item = await conn.fetchrow("SELECT * FROM travel_trip_items WHERE reference='HTR4F7' AND kind='hotel'")
    async with tenant_tx(pool, "lumen") as conn:
        stay = await conn.fetchrow("SELECT * FROM travel_hotel_stays WHERE confirmation=$1",
                                   item["supplier_confirmation"])
    assert stay["seller_tenant_id"] == "harborline" and stay["seller_reference"] == "HTR4F7"
```

- [ ] **Step 2: Run** `uv run pytest packages/travel-core/tests/test_seed_scenarios.py -q` — Expected: FAIL.
- [ ] **Step 3: Rewrite `seed.json`** and the loader (`seed`, `_seed_tenant`, `_seed_trips`) per the Interfaces.
- [ ] **Step 4: Run** the same command — Expected: PASS.
- [ ] **Step 5: Refit existing tests.** Run `uv run pytest -q > .superpowers/sdd/refit.log 2>&1; tail -5 .superpowers/sdd/refit.log`. For each failure caused only by old seed data, switch the test to the new Skyline data and the `skyline_call` fixture (Delhi→BLR → New York→Paris, old references → the new seeded Skyline references, Saver→Basic, old amounts → recomputed from the new fares/rules). A test whose *behaviour* assertion no longer holds is a finding: ledger it, do not weaken it.
- [ ] **Step 6: Run** `uv run pytest -q` — Expected: all pass (count ≥ 117 + new). Remove the xfail in `test_schema_rls.py`; re-run — Expected: all pass.
- [ ] **Step 7: Commit** — `git commit -m "feat: rebuild seed as four tenants with trip inventory; refit tests"`

---

### Task 3: Hotel and car backend (supplier side)

**Files:**
- Create: `travel/stays.py`, `tests/test_stays.py`
- Modify: `travel/backend.py`, `travel/mock.py` (`class MockTravelBackend(MockStaysMixin)`)

**Interfaces:**
- Produces in `backend.py`:

```python
ItemKind = Literal["flight", "hotel", "car"]

@dataclass(frozen=True)
class RatePlan:
    kind: Literal["hotel", "car"]; plan: str; price_pct: int; changeable: bool; change_fee: int
    refundable: bool; cancel_fee_units: int; cutoff_hours: int; late_cancel_units: int | None

@dataclass(frozen=True)
class StayOffer:   # one hotel for given dates; prices per plan, total for the stay
    hotel_id: str; name: str; city: str; stars: int; check_in: date; nights: int; prices: dict[str, int]

@dataclass(frozen=True)
class CarOffer:
    car_id: str; brand: str; city: str; category: str; pickup_date: date; return_date: date; prices: dict[str, int]

@dataclass(frozen=True)
class Reservation:  # a hotel stay or car rental, as the supplier holds it
    kind: Literal["hotel", "car"]; confirmation: str; item_id: str; rate_plan: str; start: date; end: date
    names: tuple[str, ...]; amount: int; status: Literal["confirmed", "cancelled", "void"]; version: int
    seller_reference: str | None

@dataclass(frozen=True)
class ItemQuote:   # what booking / changing / cancelling one hotel or car item costs
    action: Literal["book", "change", "cancel"]; kind: Literal["hotel", "car"]; confirmation: str | None
    version: int; item_id: str; rate_plan: str; start: date; end: date; names: tuple[str, ...]
    amount_due: int; fee: int; refund: int; new_amount: int
    def to_payload(self) -> dict: ...
    @classmethod
    def from_payload(cls, payload: dict) -> "ItemQuote": ...
```

  (`start`/`end` = check-in/check-out for hotels, pickup/return for cars; `end - start` = nights or days.)
- Produces in `stays.py`:

```python
def price_stay(nightly_rate: int, nights: int, price_pct: int) -> int
def price_rental(daily_rate: int, pickup: date, return_date: date, price_pct: int) -> int
class MockStaysMixin:
    async def granted(self, supplier: str, seller: str, kind: ItemKind) -> bool
    async def rate_plans(self, tenant_id: str, kind: Literal["hotel", "car"]) -> list[RatePlan]
    async def search_hotels(self, tenant_id: str, city: str, check_in: date, nights: int, guests: int, *, seller: str | None = None) -> list[StayOffer]
    async def search_cars(self, tenant_id: str, city: str, pickup: date, return_date: date, *, seller: str | None = None) -> list[CarOffer]
    async def get_reservation(self, tenant_id: str, kind: Literal["hotel","car"], confirmation: str, *, seller: str | None = None) -> Reservation | None
    async def quote_item(self, tenant_id: str, kind, item_id: str, rate_plan: str, start: date, end: date, names: tuple[str, ...], *, seller: str | None = None) -> ItemQuote
    async def quote_item_change(self, tenant_id: str, kind, confirmation: str, start: date, end: date, *, item_id: str | None = None, rate_plan: str | None = None, seller: str | None = None) -> ItemQuote
    async def quote_item_cancel(self, tenant_id: str, kind, confirmation: str, *, seller: str | None = None, now: datetime | None = None) -> ItemQuote
    async def execute_item(self, tenant_id: str, quote: ItemQuote, idempotency_key: str, *, seller: str | None = None, seller_reference: str | None = None) -> Reservation
    async def void_item(self, tenant_id: str, kind, confirmation: str, key_prefix: str, *, seller: str | None = None) -> None
```

  Rules: every method with `seller` given first runs `SELECT 1 FROM partner_grants WHERE seller_tenant_id=$1 AND kind=$2`
  inside the same `tenant_tx(tenant_id)`; none → `TravelError("supplier_not_granted", ...)`. Availability = capacity
  minus confirmed reservations overlapping each night/day. `execute_item` refuses with `price_changed` /
  `sold_out` / `booking_changed` (version) like `MockTravelBackend.execute`, and returns the first result for a
  repeated key. Confirmations: 8 chars from `REFERENCE_ALPHABET`, prefixed `L` (lumen) / `R` (roadway) — use the
  tenant id's first letter uppercased. `now` defaults to `datetime.now(UTC)`; tests pass it.

- [ ] **Step 1: Write failing tests** in `test_stays.py` (use dates relative to `date.today()` like the seed):

```python
def test_price_stay_and_rental():
    assert price_stay(1900000, 5, 100) == 9500000
    assert price_stay(1700000, 12, 85) == 17340000
    assert price_rental(560000, date(2027,1,15), date(2027,1,20), 90) == 2520000

async def test_search_hotels_offers_three_stars_with_both_plans(backend):
    offers = await backend.search_hotels("lumen", "Paris", TODAY + timedelta(20), 5, 2, seller="harborline")
    assert [o.stars for o in offers] == [3, 4, 5]
    assert offers[1].prices == {"Flexible": 9500000, "Non-refundable": 8075000}

async def test_ungranted_seller_is_refused(backend):
    with pytest.raises(TravelError) as e:
        await backend.search_hotels("lumen", "Paris", TODAY + timedelta(20), 5, 2, seller="skyline")
    assert e.value.code == "supplier_not_granted"

async def test_stay_across_month_end_counts_each_night(backend): ...   # book PAR-5 (2 rooms) twice over nights
    # crossing a month end; a third overlapping search must not offer PAR-5; a stay starting the next day must.

async def test_flexible_hotel_cancel_free_before_48h_first_night_after(backend): ...   # refund == amount / then amount - nightly
async def test_non_refundable_hotel_change_refused_cancel_refund_zero(backend): ...     # code "not_changeable"; refund 0
async def test_saver_car_cancel_costs_one_day_change_fee_2000(backend): ...           # fee 504000 for PAR-MID; change fee 200000
async def test_no_change_or_cancel_after_start(backend): ...                           # code "item_started"
async def test_execute_item_is_idempotent_and_refuses_sold_out(backend): ...
async def test_void_only_within_30_minutes_same_key_prefix(backend): ...
async def test_three_guests_refused(backend): ...                                      # code "too_many_guests"
```

  Each `...` test's assertions use the Global Constraints rate table values exactly.
- [ ] **Step 2: Run** `uv run pytest packages/travel-core/tests/test_stays.py -q` — Expected: FAIL (import errors).
- [ ] **Step 3: Implement** the dataclasses and `MockStaysMixin`.
- [ ] **Step 4: Run** the same — Expected: PASS. Then `uv run pytest -q` — Expected: all pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: mock hotel and car supplier backend with rate plans"`

---

### Task 4: Seller trip store

**Files:**
- Create: `travel/trips.py`, `tests/test_trips.py`
- Modify: `travel/backend.py` (Trip dataclasses)

**Interfaces:**
- Produces in `backend.py`:

```python
@dataclass(frozen=True)
class TripItem:
    position: int; kind: ItemKind; supplier_tenant_id: str; supplier_confirmation: str; summary: dict
    amount_paid: int; status: Literal["confirmed", "changed", "cancelled"]

@dataclass(frozen=True)
class Trip:
    reference: str; status: Literal["confirmed", "partly_cancelled", "cancelled"]; version: int
    service_fee: int; service_fee_refunded: bool; travellers: tuple[Passenger, ...]
    items: tuple[TripItem, ...]; customer_id: str | None
```

- Produces in `trips.py`:

```python
class TripStore:
    def __init__(self, pool: asyncpg.Pool): ...
    async def suppliers(self, seller: str, kind: ItemKind) -> list[str]
    async def service_fee_per_traveller(self, seller: str) -> int
    async def new_reference(self, seller: str) -> str          # unique among travel_trips and travel_bookings
    async def get_trip(self, seller: str, reference: str) -> Trip | None
    async def trip_for_key(self, seller: str, idempotency_key: str) -> Trip | None
    async def create_trip(self, seller: str, reference: str, travellers: tuple[Passenger, ...], email: str | None,
                          customer_id: str | None, service_fee: int, items: list[TripItem], idempotency_key: str) -> Trip
    async def add_items(self, seller: str, reference: str, items: list[TripItem]) -> Trip
    async def update_item(self, seller: str, reference: str, position: int, *, status: str,
                          supplier_confirmation: str | None = None, summary: dict | None = None,
                          amount_paid: int | None = None) -> Trip
    async def refund_service_fee(self, seller: str, reference: str) -> Trip
```

  `create_trip` reuses `MockTravelBackend._customer_for` semantics (email on file links the customer, else a new
  customer from the lead traveller) — extract that helper to a module-level function both can call.
  Trip status: all items cancelled → `cancelled`; some → `partly_cancelled`. Every method uses `tenant_tx(pool, seller)`.

- [ ] **Step 1: Write failing tests** in `test_trips.py`: `test_suppliers_lists_only_this_sellers_rows` (harborline hotel → `["lumen"]`; skyline hotel → `[]`), `test_service_fee_setting` (harborline 99900, skyline 0), `test_create_and_get_trip_round_trip`, `test_trip_status_follows_items`, `test_new_reference_alphabet_and_uniqueness` (6 chars, alphabet `REFERENCE_ALPHABET`, not equal to any seeded ref), `test_trip_for_key_returns_first_trip`.
- [ ] **Step 2: Run** `uv run pytest packages/travel-core/tests/test_trips.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** `TripStore` and the dataclasses.
- [ ] **Step 4: Run** — Expected: PASS; `uv run pytest -q` all pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: seller-side trip store"`

---

### Task 5: Supplier hop (+ grant checks on flight methods)

**Files:**
- Create: `tools/suppliers.py`, `tests/test_suppliers.py`
- Modify: `travel/mock.py` (add keyword-only `seller: str | None = None` to `get_booking`, `search_flights`,
  `fare_rules`, `search_alternatives`, `quote_booking`, `quote_change`, `quote_cancel`, `execute`; when given, check
  `partner_grants` for kind `flight` inside the same `tenant_tx`; `execute` with `seller` and a new
  `seller_reference: str | None = None` writes `travel_bookings.seller_tenant_id/seller_reference`; add
  `void_booking(tenant_id, reference, key_prefix, *, seller)` with the same 30-minute rule), `travel/backend.py`
  (protocol signatures).

**Interfaces:**
- Consumes: Task 3 `MockStaysMixin` methods, Task 4 `TripStore.suppliers`.
- Produces:

```python
class SupplierHop:
    def __init__(self, pool, backend, trips: TripStore, seller: str, conversation_id: UUID,
                 spawn: Callable[[Coroutine], None]): ...
    async def suppliers(self, kind: ItemKind) -> list[str]
    async def call(self, supplier: str, kind: ItemKind, action: str, method: str, *args, **kwargs)
```

  `call` refuses (`TravelError("supplier_not_granted")`) unless `supplier in await self.suppliers(kind)`; then
  `await getattr(backend, method)(supplier, *args, seller=self.seller, **kwargs)`; then spawns an audit insert into
  `supplier_calls` (seller tenant, status `ok` or the `TravelError.code`, or `tool_failed`) via `spawn` so it never
  blocks. Re-raises the original error after auditing.

- [ ] **Step 1: Write failing tests**: `test_hop_refuses_supplier_not_in_seller_list` (delete harborline's lumen
  row → refused, audit status `supplier_not_granted`), `test_hop_refuses_without_supplier_grant` (delete lumen's
  grant row → backend refuses inside lumen's tx), `test_hop_writes_audit_row_without_blocking`,
  `test_flight_methods_check_grant_when_seller_given` (`search_flights("skyline", ..., seller="lumen")` → refused),
  `test_execute_with_seller_records_seller_reference`, `test_offer_ids_from_another_call_are_refused` (in Task 6 file;
  listed here because the hop is what it protects — write it in Task 6).
- [ ] **Step 2: Run** `uv run pytest packages/travel-core/tests/test_suppliers.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** `SupplierHop` and the mock `seller=` checks.
- [ ] **Step 4: Run** — Expected: PASS; `uv run pytest -q` all pass (direct Skyline tests unaffected: `seller` defaults to None).
- [ ] **Step 5: Commit** — `git commit -m "feat: grant-checked supplier hop with audit"`

---

### Task 6: Trip search, prepare, commit and verification tools

**Files:**
- Create: `tools/trip_tools.py`, `tests/test_trip_tools.py`
- Modify: `tools/definitions.py`, `tools/gateway.py` (`class Conversation(TripTools)`; construct `TripStore` and
  `SupplierHop` in `ToolGateway`/`Conversation`; `_find_booking` tries `TripStore.get_trip` first and verifies by
  any trip traveller's full name; `_commit` dispatches to `self._commit_trip(...)` when the held payload has key
  `"trip"`; `_result_summary` handles `"hotels"`/`"cars"`), `voice/settings.py` (prompt: for a package, search each
  part, then `prepare_trip` once and read the itemised total including the service fee; keyterms add "Flexible",
  "Non-refundable", "Saver", "Basic", "Standard", "Flex", "hotel", "car").

**Interfaces:**
- New tool args in `definitions.py`:

```python
class SearchHotels(Args): city: str; check_in: date; nights: int = Field(ge=1, le=30); guests: int = Field(default=1, ge=1, le=9)
class SearchCars(Args): city: str; pickup_date: date; return_date: date
class TripFlight(Args): flight_id: str; fare_class: str = ""
class TripHotel(Args): offer_id: str; rate_plan: str
class TripCar(Args): offer_id: str; rate_plan: str
class PrepareTrip(Args):
    flights: list[TripFlight] = Field(default=[], max_length=4)
    hotels: list[TripHotel] = Field(default=[], max_length=3)
    cars: list[TripCar] = Field(default=[], max_length=3)
    travellers: list[FullName] = Field(min_length=1, max_length=9)
    email: str | None  # same pattern as PrepareBooking
```

  `TOOLS` gains `search_hotels`, `search_cars`, `prepare_trip` (`defer_until_eot=True`). Descriptions say: search
  results carry `offer_id`s; `prepare_trip` books nothing, returns one itemised read-back with the service fee and
  total; on a verified trip it adds items to it (no service fee).
- `TripTools` methods (on `Conversation`; state: `self._offered_stays: dict[str, tuple[str, StayOffer]]`,
  `self._offered_cars: dict[str, tuple[str, CarOffer]]` keyed by offer id `"{supplier}:{item_id}:{start}:{end}"`,
  value `(supplier, offer)`; `self._offered` flights extended to remember the supplier per flight_id;
  `self._verified_trip: str | None`):
  - `async def _search_hotels(self, args: d.SearchHotels) -> dict` / `_search_cars` — across `hop.suppliers(kind)`,
    up to 3 offers per supplier, each with both plans' totals and terms (from `rate_plans`).
  - `_search_flights` (existing) — when the tenant has flight suppliers, search through the hop; else as today.
  - `async def _prepare_trip(self, args: d.PrepareTrip) -> dict` — unknown offer/flight id → `TravelError("offer_not_offered")`; quotes every item via the hop; holds payload `{"trip": {"reference": verified_trip_or_None, "items": [...], "travellers": [...], "email": ..., "service_fee": n_travellers * fee or 0 when adding}}` through `self._hold`; read-back fields `items` (one line each: what, when, plan, price), `service_fee`, `total_to_pay`.
  - `async def _commit_trip(self, row) -> dict` — the algorithm below; on success sets `self._verified_trip`,
    outcome `booked`, summary `"Booked trip {ref}: {n} items"`, `conversations.booking_reference = ref`.

  Commit algorithm (decided here; the spec leaves the order to the builder):

```text
key = f"{conversation_id}:{confirmation_id}"
if trips.trip_for_key(seller, key): return its result            # retry after success
ref = held reference or trips.new_reference(seller)
done = []
for position, item in enumerate(items):
    try: reservation = hop.call(supplier, kind, "book", execute..., idempotency_key=f"{key}:{position}",
                                seller_reference=ref)
    except TravelError as e:
        for d in done: hop.call(d.supplier, d.kind, "void", void..., key_prefix=key)   # best effort, audited
        raise TravelError(e.code, f"{describe(item)} is no longer available ({e.message}). "
                                  "Nothing was booked. Search that part again and prepare the trip again.")
    done.append(...)
create_trip(...) or add_items(...) with idempotency_key=key
```

- [ ] **Step 1: Write failing tests** in `test_trip_tools.py` (helpers `use`/`agree` as in `test_booking.py`;
  `call` = harborline). Trip dates: `date(2027, 1, 15)` → `date(2027, 2, 1)`, Paris 15–20 Jan, Rome 20 Jan–1 Feb:

```python
async def test_full_trip_one_readback_one_reference(call, pool):
    held = await held_full_trip(call)            # 3 flights Standard, PAR-4 Flexible, ROM-5 Non-refundable,
                                                 # PAR-ECO Flexible, ROM-MID Saver, travellers Asha & Vikram Rao
    assert len(held["items"]) == 7 and held["service_fee"] == "1,998 INR"
    assert held["total_to_pay"] == money(sum_of_item_prices + 199800, "INR")
    agree(call)
    done = await use(call, "commit_booking", confirmation_id=held["confirmation_id"])
    ref = done["trip"]["reference"]
    async with tenant_tx(pool, "lumen") as conn:
        assert await conn.fetchval("SELECT count(*) FROM travel_hotel_stays WHERE seller_reference=$1", ref) == 2
    async with tenant_tx(pool, "harborline") as conn:
        assert await conn.fetchval("SELECT count(*) FROM travel_hotel_stays") == 0   # never in the seller's rows

async def test_no_commit_without_yes(call): ...                       # error "not_confirmed"
async def test_commit_trip_retry_resumes_without_duplicates(call, pool): ...   # make item 4 raise once
    # (monkeypatch execute_item), retry same confirmation_id → one trip, 7 supplier rows total
async def test_sold_out_item_voids_earlier_items(call, pool): ...     # fill ROM-5 between prepare and commit →
    # error names "Rome", flights/PAR stays now status 'void', no travel_trips row
async def test_offer_ids_from_another_call_are_refused(gateway): ...  # offer id from call A used in call B
async def test_supplier_confirmation_does_not_verify(call): ...       # find_booking with a Lumen confirmation → not_verified
async def test_trip_reference_and_full_name_verify(call): ...         # HTR4F7 + seeded traveller → items listed
async def test_suppliers_never_get_email(call, pool): ...             # skyline travel_customers.email IS NULL for trip legs
async def test_skyline_direct_booking_has_no_service_fee(skyline_call): ...
async def test_adding_items_to_verified_trip_charges_no_fee(call): ...
```

- [ ] **Step 2: Run** `uv run pytest packages/travel-core/tests/test_trip_tools.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** definitions, `TripTools`, gateway wiring, prompt.
- [ ] **Step 4: Run** — Expected: PASS; `uv run pytest -q` all pass (voice-gateway settings tests may assert keyterms/prompt — update the expected values, not the behaviour).
- [ ] **Step 5: Commit** — `git commit -m "feat: book multi-supplier trips with one read-back"`

---

### Task 7: Change and cancel trip items

**Files:**
- Create: `tests/test_trip_changes.py`
- Modify: `tools/definitions.py`, `tools/trip_tools.py`, `tools/gateway.py`

**Interfaces:**
- Args changes: `PrepareChange` gains `item: int | None = None` (trip item number from `find_booking`; required for
  trips); `search_rebooking_options`, `get_fare_rules`, `prepare_cancellation` take
  `class ItemArg(Args): item: int | None = None` (`None` on a trip = whole trip for cancellation; required otherwise).
  New: `class PrepareHotelChange(Args): item: int; check_in: date | None = None; nights: int | None = Field(None, ge=1, le=30); rate_plan: str | None = None`
  and `class PrepareCarChange(Args): item: int; pickup_date: date | None = None; return_date: date | None = None; category: str | None = None`
  (`category` maps to the same company's car in the same city). Tools `prepare_hotel_change`,
  `prepare_car_change` (`defer_until_eot=True`); `commit_change` / `cancel_booking` unchanged.
- Held payloads: `{"trip_item": {"reference", "position", "supplier", "kind", "quote": <Quote or ItemQuote payload>}}`
  or `{"trip_cancel": {"reference", "items": [...], "refund_service_fee": bool}}`. `_commit` dispatches on the key.
- Whole-trip cancel quotes every non-cancelled item; refund = sum of item refunds, plus the service fee only when
  some flight item's flight has `status == 'cancelled'` (airline-caused). Items that refuse to cancel
  (`item_started`) make the whole-trip quote refuse with that item named.
- After a commit: `TripStore.update_item(...)`; trip status recomputed; outcome `changed` / `cancelled`.

- [ ] **Step 1: Write failing tests** (seeded trips from Task 2):

```python
async def test_flexible_hotel_date_change_charges_difference(call): ...   # HTR4F7: +1 night → total_to_pay == one PAR-4 Flexible night
async def test_non_refundable_hotel_change_refused(call): ...             # HNR8K2 → error "not_changeable"
async def test_non_refundable_hotel_cancel_refunds_zero(call): ...         # refund "0 INR"
async def test_saver_car_cancel_costs_one_day(call): ...                   # HSV3C9 → fee 5,040 INR
async def test_hotel_inside_48h_change_refused_cancel_first_night(call): ...  # HLT2N5
async def test_airline_cancelled_leg_rebooks_free(call): ...               # HDX6P4 item for SK205 → total_to_pay "0 INR"
async def test_whole_trip_cancel_refunds_fee_only_if_airline_cancelled(call): ...  # HDX6P4 includes 999 × travellers; HTR4F7 excludes it
async def test_cancelled_trip_says_so(call): ...                           # HCX9M3 → status "cancelled", no quote
async def test_item_number_required_for_trip_changes(call): ...            # prepare_change without item on a trip → error "item_required"
async def test_change_goes_to_the_items_supplier_only(call, pool): ...     # Roadway row version bumped, Lumen untouched
```

- [ ] **Step 2: Run** `uv run pytest packages/travel-core/tests/test_trip_changes.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS; `uv run pytest -q` all pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: change and cancel trip items and whole trips"`

---

### Task 8: Demo history, scenarios doc, CLI defaults

**Files:**
- Modify: `demo_history.py` (`TENANT_ID = "harborline"`; demo calls include trip bookings, item changes and
  cancels; demo trips are seller-side rows only with references matching a `DEMO_TRIP_PATTERN` and item
  `supplier_confirmation` values starting `DEMO-`; `clear()` deletes them), `cli.py` (`chat` defaults to
  `harborline`), `docs/E2E-VOICE-SCENARIOS.md` (rewrite: call +1 570 832 2674 → Theo; one section per seeded trip
  and per Skyline direct scenario, plus the full New York → Paris → Rome → New York booking script),
  `tests/test_seed_scenarios.py` (one test per scenario row, asserting the outcome the doc promises),
  `tests/test_booking.py` demo-history tests.

**Interfaces:** Consumes Tasks 2–7. Produces `demo_history.generate(pool, seed) -> dict` (same signature; returned
`calls` ~2000 as today).

- [ ] **Step 1: Write failing tests**: `test_demo_history_includes_trip_calls` (some demo conversations with
  outcome `booked` whose `booking_reference` exists in harborline `travel_trips`), `test_demo_history_never_writes_supplier_rows`
  (lumen/roadway/skyline row counts unchanged by `generate`), one `test_scenario_<ref>` per doc row.
- [ ] **Step 2: Run** `uv run pytest packages/travel-core/tests/test_seed_scenarios.py packages/travel-core/tests/test_booking.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** and rewrite the doc.
- [ ] **Step 4: Run** — Expected: PASS; `uv run pytest -q` all pass; `uv run travel-core seed --history` prints `demo data reset` and `demo history: {... 'calls': ~2000 ...}`.
- [ ] **Step 5: Commit** — `git commit -m "feat: trip demo history and rewritten voice scenarios"`

---

### Task 9: Console shows trips and supplier reservations

**Files:**
- Modify: `apps/console/src/travel_console/admin_api.py`, `admin_static/js/views/calls.js`,
  `admin_static/js/views/business.js`, `apps/console/tests/test_admin_api.py`

**Interfaces:**
- `TENANT_ID` default `"harborline"`.
- Revenue/booking-count queries count `travel_trips` (amount = sum of item `amount_paid` + `service_fee` −
  refunds) as well as direct `travel_bookings` with `seller_tenant_id IS NULL`.
- `GET /calls/{id}` adds `trip: {reference, status, service_fee, items: [{kind, supplier, confirmation, summary, amount, status}]}` when `booking_reference` is a trip.
- New `GET /reservations?kind=flight|hotel|car` → this tenant's supplier-side rows with `sold_by` and `seller_reference`.
- Still one tenant per request via `tenant_tx(pool, TENANT_ID)`.

- [ ] **Step 1: Write failing tests** in `test_admin_api.py`: `test_call_detail_shows_trip_items` (harborline),
  `test_reservations_marks_seller` (with `ADMIN_TENANT_ID=lumen` monkeypatched → rows with `sold_by == "harborline"`),
  `test_overview_revenue_includes_trips_and_fee`.
- [ ] **Step 2: Run** `uv run pytest apps/console -q` — Expected: FAIL.
- [ ] **Step 3: Implement** API + views (calls drawer lists trip items; business page gets a Reservations table).
- [ ] **Step 4: Run** `uv run pytest -q` — Expected: all pass. Manual: `uv run console`, open `/admin/`, one trip call drawer, light and dark, no console errors, no horizontal scroll at 375 px.
- [ ] **Step 5: Commit** — `git commit -m "feat: console shows trips and supplier reservations"`

---

### Task 10: Docs and final checks

**Files:** `docs/ARCHITECTURE.md` (four tenants, supplier hop), `docs/FLOW.md` (trip booking path: tool →
`TripTools` → `SupplierHop` → backend in supplier tx → `TripStore`), `docs/CHECKLIST.md` (new test count, seed
output, console check on harborline + one supplier), `docs/features/FEATURE-multi-tenant-trips.md` (start-to-finish
record, model Claude Opus 5.5), `docs/HANDOVER.md` (rewrite stale Skyline-domestic entries; five-line session note),
mark `docs/superpowers/plans/2026-12-25-e2e-booking-demo.md` superseded at its top.

- [ ] **Step 1: Run** `uv run pytest -q` — Expected: all pass, count recorded in CHECKLIST.
- [ ] **Step 2: Run** `uv run ruff check .` — Expected: `All checks passed!`; `uv run ruff format --check packages apps` — Expected: `N files already formatted`.
- [ ] **Step 3: Run** `uv run travel-core migrate` twice on a fresh DB — Expected: `applied: 001_schema.sql, 002_unified.sql, 003_trips.sql`, then `applied: nothing new`.
- [ ] **Step 4: Update the docs above.**
- [ ] **Step 5: Commit** — `git commit -m "docs: multi-tenant trips architecture, flow, checklist, handover"`

---

## Self-Review Notes

- Spec coverage: tenants/grants (T1, T2), hop + audit + data minimisation (T5, T6), hotel/car rules (T3), trips +
  fee (T4, T6, T7), saga/void/retry (T6), change/cancel per item and whole trip (T7), seed rebuild + live records kept
  (T2), scenarios + demo history (T8), console (T9), CONSTRAINTS/BUSINESS/DECISIONS (T1), remaining docs (T10).
- Decisions made here that the spec left to the builder: offer id format, item caps 4/3/3, confirmation prefix
  letters, demo-history trips are seller-side only, separate `prepare_hotel_change` / `prepare_car_change` tools,
  commit order (supplier items first, seller trip last), `call` fixture switches to harborline.
