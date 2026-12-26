# Multi-tenant trip packages (flights + hotels + cars) — Design

**Date:** 2026-12-25 · **Model:** Claude Opus 5.5 · **Status:** approved by owner 2026-12-25 (with service fee)
**Supersedes:** the hotel/car and seed parts of `2026-12-25-e2e-booking-demo-design.md`. The demo *driver* (how a
scripted caller is spoken into a call) is a separate design that comes after this one.

## Intent and why

The agent should book, change and cancel a complete trip on one call: New York → Paris → Rome → New York, 15 Jan –
1 Feb 2027, with flights, a hotel in each city and a car in each city. The package is assembled from **several
tenants**: a travel agency sells it, an airline, a hotel group and a car-rental company supply the parts. This is the
hackathon demo's showpiece: one phone call, a real multi-supplier itinerary, one booking reference, and each company
sees only its own part in its own console.

## Owner decisions (2026-12-25)

1. Hotels and cars are added, with **change and cancel**, not just booking.
2. The existing seeded data for **both** tenants is deleted and rebuilt around the new features.
3. A package **draws from several tenants** (not one tenant selling everything).
4. Cross-tenant access uses the **supplier hop through the tool gateway** (approach B below).
5. **Everything is priced in INR.**
6. The seller charges a **service fee of ₹999 per traveller** per new trip (business rule 10).

These change business rules and CONSTRAINTS #2, so the build records them in BUSINESS.md, DECISIONS.md and
CONSTRAINTS.md (amendment text below).

## Goals

- One call books a whole trip: 3 flights, 2 hotel stays, 2 car rentals, one read-back, one "yes", one trip reference.
- On a later call, the caller (verified by trip reference + full name) can change or cancel **one item** (a flight leg,
  a hotel stay, a car) or cancel the **whole trip**. Each item's fee/refund comes from its supplier's rules.
- Every supplier's reservation lives in that supplier's own tenant rows, under its own row-level security.
- The seed offers real choice: several departures and fare classes, three hotel quality levels, three car categories,
  and a cheap-but-strict vs flexible rate on every hotel and car.
- The existing flight-only behaviour keeps working for an airline selling its own flights directly.

## Non-goals

- The scripted-caller demo driver (next design).
- Real GDS / hotel / car integrations. Everything stays on the mock backend.
- Moving a stay to a different hotel or a rental to a different company *as a change*. That is "cancel the item, add
  a new one" (both supported), not a change.
- Multi-currency. One currency, INR, across all tenants.
- Cross-tenant partner onboarding UI. Grants are seeded.

## Anti-goals (a failure even if it works)

- Any widening of row-level security policies, or any query that sees two tenants' rows at once.
- A supplier tenant receiving the caller's phone number or email.
- A partial trip left behind silently (some items booked, caller told "failed", or vice versa).
- The agent computing a fee, refund or total itself.

## Constraints

- CONSTRAINTS #1 unchanged: the call's tenant comes only from the dialled number / signed stream token. Supplier
  tenant ids come only from the seller's own supplier list, never from the caller or the model.
- CONSTRAINTS #2 amended (text below). RLS policies themselves do not change.
- CONSTRAINTS #4/#5/#7 unchanged: no payment details by voice (payment link only), the audio loop never waits on the
  database, every write is idempotent and needs a spoken "yes" to an exact read-back.
- No new dependencies.

**Proposed CONSTRAINTS #2 amendment:** *"A seller tenant may act inside a supplier tenant's context only through the
tool gateway's supplier hop, only when the seller's own supplier list and the supplier's own grant both name that
pair and that item kind, and every hop writes an audit row in the seller's tenant. RLS policies are unchanged; no
query ever sees two tenants' rows. (Owner decision 2026-12-25.)"*

## Approaches considered

| Approach | Trade-off | Chosen? |
|---|---|---|
| A. Shared rows via partner grants: widen RLS so a seller reads a supplier's inventory; writes via a SECURITY DEFINER function | Changes the security rule on every inventory table; one policy mistake leaks across all tenants | No |
| **B. Supplier hop in the tool gateway:** gateway checks the grant, then calls the backend inside the supplier's own tenant context | RLS untouched; mirrors an agency calling a hotel's booking system. Cross-tenant step lives in app code, so it must be the only place that can open another tenant's context | **Yes (owner)** |
| C. One shared catalogue with no tenant on inventory | Breaks CONSTRAINTS #2 outright | No |

## Tenants (seed)

All INR. Names are proposals carried over from the earlier owner-to-confirm list plus two new suppliers.

| Tenant id | Name | Role | Phone | Agent |
|---|---|---|---|---|
| `harborline` | Harborline Travel | **Seller.** Owns the call, the customer, the trip and the trip reference | **+15708322674** (the real Twilio number moves here from Skyline) | Theo |
| `skyline` | Skyline Airways | Flight supplier; also still sells its own flights directly (flight-only, as today) | none (browser call / `travel-core chat`) | Maya |
| `lumen` | Lumen Hotels | Hotel supplier (Paris + Rome) | none | Lena |
| `roadway` | Roadway Rentals | Car supplier (Paris + Rome) | none | Rio |

Every tenant row keeps the required agent/persona/voice fields so any of them can take a direct call later; only
Harborline has a number in this build. Grants: Harborline → Skyline (flight), Lumen (hotel), Roadway (car).

## How it works

### Two-sided supplier contract (no RLS change)

- **Seller side** — `travel_suppliers` (tenant_id = seller, supplier_tenant_id, kind ∈ {flight, hotel, car}): the
  seller's own list of who it may sell. Read inside the seller's context.
- **Supplier side** — `partner_grants` (tenant_id = supplier, seller_tenant_id, kinds): the supplier's own consent.
- **The hop** (one module, e.g. `travel_core/tools/suppliers.py`, the *only* code allowed to pass a tenant id other
  than the call's own into the backend): for kind K it lists the seller's suppliers of kind K, then for each supplier
  calls the backend with the supplier's tenant id. The backend's first step inside the supplier's transaction is to
  read the supplier's own `partner_grants` row for this seller and kind; no row → refuse (`supplier_not_granted`).
  So both sides must agree, each checked in its own tenant context, and no query ever spans two tenants.
- **Audit** — every hop writes `supplier_calls` (tenant_id = seller, conversation_id, supplier_tenant_id, action,
  result code, at) as a fire-and-forget task like today's tool_calls rows (CONSTRAINTS #5).
- **Data passed to suppliers:** traveller first/last names, dates, chosen offer, and the seller's trip reference as an
  external reference. Never the caller's phone or email; the customer record stays at the seller.

### Data model

Supplier-side (each in the supplier's own tenant, RLS as today):

- Flights: existing `travel_flights`, `travel_fare_rules`, `travel_bookings`, `travel_passengers`. A trip's flight leg
  is an ordinary Skyline booking (one flight per booking, as today), plus two new nullable columns
  `seller_tenant_id`, `seller_reference` so Skyline's console can show "sold by Harborline, trip ABC123".
- Hotels: `travel_hotels` (hotel_id, name, city, stars, rooms = capacity per night), `travel_rate_plans`
  (plan, kind hotel|car, price multiplier, change/cancel terms — see rules), `travel_hotel_stays`
  (confirmation, hotel_id, rate_plan, check_in, nights, guest names, amount, status, version, seller fields).
- Cars: `travel_cars` (car_id, supplier brand shown to caller, city, category, daily_rate, fleet = capacity per day),
  `travel_car_rentals` (confirmation, car_id, rate_plan, pickup_date, return_date, driver name, amount, status,
  version, seller fields).
- Availability is computed: capacity minus confirmed reservations overlapping each night/day.
- Idempotency: each supplier write is keyed; the write log must not be tied by FK to `travel_bookings` only (today's
  `travel_writes` is), so hotel/car writes get an equivalent keyed log. Builder's choice of shape.

Seller-side (Harborline):

- `travel_trips` (reference, customer_id, status confirmed|cancelled|partly_cancelled, version, service_fee,
  service_fee_refunded, created_at).
- `travel_trip_items` (reference, position, kind, supplier_tenant_id, supplier_confirmation, summary jsonb for
  read-back and console, amount_paid, status).
- Existing `travel_customers` (lead traveller; email links an existing customer, BUSINESS rule 7).
- `pending_confirmations` holds the trip quote (all items) exactly as read to the caller.
- `conversations.booking_reference` holds the trip reference for trip calls.

### Agent tools

Lean set so the model stays reliable. Existing names keep their meaning for flight-only direct sales.

| Tool | What it does |
|---|---|
| `search_flights` | As today. For a seller it goes through the hop to its flight suppliers. |
| `search_hotels` (city, check_in, nights, guests) | Offers across granted hotel suppliers: name, stars, both rate plans with total and terms. |
| `search_cars` (city, pickup_date, return_date) | Offers across granted car suppliers: brand, category, both rate plans with total and terms. |
| `prepare_trip` (flights[{flight_id, fare_class}], hotels[{offer_id, rate_plan}], cars[{offer_id, rate_plan}], travellers, email) | Quotes every item at its supplier and holds **one** itemised read-back with one total. Also used to **add** items to an already-verified trip. |
| `commit_booking` (confirmation_id) | As today; executes the held trip quote. |
| `find_booking` (reference, full name) | Verifies against the seller's trip; returns every item with status. Still works for a direct Skyline booking. |
| `prepare_change` (item, new choice) | Flight leg: as today (alternatives). Hotel: new dates and/or rate plan, same hotel. Car: new dates and/or category, same company and city. |
| `prepare_cancellation` (item or whole trip) | Quotes fee/refund per item from each supplier's rules; whole-trip = sum, itemised. |
| `commit_change`, `cancel_booking` | As today. |
| `search_rebooking_options`, `get_flight_status`, `get_fare_rules`, `lookup_policy`, `request_human` | As today; flight ones take a trip item where the booking is a trip. |

Every hold still goes through `_hold`/`_commit` (one pending quote per conversation, newest supersedes, spoken yes
required, idempotency key = conversation + confirmation).

### Committing a multi-supplier trip (no distributed transaction)

`commit_booking` on a trip quote executes items in order, each with key
`{conversation_id}:{confirmation_id}:{position}`, then writes the seller's trip. If an item is refused (price moved,
sold out):
1. Already-made items of **this confirmation** are **voided** at their suppliers. A void is free and allowed only for a
   reservation made under the same confirmation within the last 30 minutes (so a non-refundable rate can still be
   unwound when the package fails). *Builder's call on exact window; 30 min proposed.*
2. No seller trip is written; the agent gets a clear error naming the item ("the 5-star in Rome just sold out") and
   re-quotes.
A retry of the same confirmation after a timeout resumes: done items return their first result by key.
Change/cancel of one item is a single-supplier write, as today, plus a seller-side item update.

## Business rules (proposed; owner approval recorded in BUSINESS.md)

1. **Seller of record.** The tenant that owns the call sells the trip, holds the customer and the trip reference, and
   takes payment (payment link, unchanged). Suppliers hold the reservation and their own rules.
2. **One read-back, one yes** for a new trip, itemised with a total. Each later change/cancel has its own read-back
   and yes.
3. **Fees always come from the item's supplier** (extends rule 4 to hotels and cars).
4. **Flights (Skyline):** fare classes Basic (no change, no refund), Standard (change fee ₹4,000, cancel fee ₹7,000),
   Flex (+₹9,000 supplement, free change, cancel fee ₹2,000). Airline-cancelled flight: free change or full refund.
5. **Hotels (Lumen):** *Flexible* — free change/cancel until 48 h before check-in (pay or get back the difference on a
   change); inside 48 h no change, cancel costs the first night. *Non-refundable* — 15% cheaper; no change, no refund.
6. **Cars (Roadway):** *Flexible* — free change/cancel until pickup. *Saver* — 10% cheaper; change fee ₹2,000, cancel
   fee one day's rate. No change or cancel after pickup.
7. **Hotel price** = nightly rate × nights × rate multiplier. **Car price** = daily rate × days × rate multiplier.
   Hotel price is per room (1–2 guests); a party of 3+ needs a second room (*builder: refuse with a clear message in
   this build*).
8. **Void on failed package** (above) — free, same confirmation, 30 minutes.
9. **Data to suppliers** — traveller names and trip dates only.
10. **Seller service fee (owner decision 2026-12-25):** Harborline charges **₹999 per traveller**, once per new trip.
    - Read back as its own line above the total ("Harborline service fee: ₹1,998 for 2 travellers").
    - **Not** charged on changes, and not charged again when items are added to an existing trip.
    - **Non-refundable** on cancellation (item or whole trip), even when every supplier item refunds in full.
      Exceptions: refunded when the trip is cancelled because an airline cancelled a flight leg, and never charged
      when a package fails and is voided at commit.
    - Kept in the seller's own records (trip row); suppliers never see it.
    - Stored as a per-seller setting (e.g. a `service_fee_per_traveller` value on the seller's tenant/settings row,
      0 = no fee), not in code, so another seller can charge a different amount. Direct airline sales (Skyline
      selling its own flights) have no service fee.

## Seed catalogue (all INR)

Flights are a **daily schedule** for seed day +1 … +60 so the Jan 15 – Feb 1 2027 trip is bookable when seeded any day
from 25 Dec 2026 onward, and the demo never goes stale within that window.

| Leg | Departures (local) | Base fare / person (by departure) |
|---|---|---|
| JFK → CDG | 09:00, 17:30, 22:15 | ₹44,000 / ₹41,500 / ₹38,500 |
| CDG → FCO | 07:10, 12:40, 18:55 | ₹9,800 / ₹11,200 / ₹8,900 |
| FCO → JFK | 10:15, 13:30, 16:45 | ₹47,500 / ₹45,000 / ₹43,000 |

Each × Basic / Standard / Flex. Seats per flight vary (some low, to make "only 2 left" possible).

| City | Hotel (Lumen) | Stars | Nightly (Flexible) | Rooms |
|---|---|---|---|---|
| Paris | Lumen Montmartre | 3★ | ₹11,500 | 6 |
| Paris | Lumen Saint-Germain | 4★ | ₹19,000 | 4 |
| Paris | Lumen Palais Vendôme | 5★ | ₹38,000 | 2 |
| Rome | Lumen Trastevere | 3★ | ₹9,500 | 6 |
| Rome | Lumen Spagna | 4★ | ₹17,000 | 4 |
| Rome | Lumen Villa Borghese | 5★ | ₹34,000 | 2 |

Non-refundable = 0.85 × Flexible.

| City | Category (Roadway) | Daily (Flexible) | Fleet |
|---|---|---|---|
| Paris | Economy | ₹3,800 | 5 |
| Paris | Midsize | ₹5,600 | 3 |
| Paris | SUV | ₹8,900 | 2 |
| Rome | Economy | ₹3,500 | 5 |
| Rome | Midsize | ₹5,200 | 3 |
| Rome | SUV | ₹8,400 | 2 |

Saver = 0.9 × Flexible.

**Seeded trips and bookings for change/cancel scenarios** (relative dates like today's seed; builder finalises names
and references, all fictional):
- Trip with a Flexible Paris hotel > 48 h out → change dates (difference charged or refunded).
- Trip with a Non-refundable Rome hotel → change and cancel refused, refund 0.
- Trip with a Saver car → cancel costs one day.
- Trip whose CDG→FCO leg is airline-cancelled → free rebook or full refund for that leg.
- Trip with a hotel check-in inside 48 h → change refused, cancel costs first night.
- An already-cancelled trip → agent says so.
- A direct Skyline flight-only booking → today's flight flows still work.

**Policies:** each tenant gets its own (Harborline: package terms, payment link, verification; Skyline: baggage,
check-in; Lumen: check-in/out times, city tax; Roadway: licence, deposit, fuel).

## Deleting the old seed (owner decision 2)

- `travel-core seed` rebuilds all four tenants from the new `seed.json`; old Skyline/Harborline travel rows,
  customers, numbers and demo-source call history are deleted. The Skyline Indian-domestic catalogue goes away.
- *My call:* **live** call records (`conversations.source = 'live'`, from real phone tests) are kept; they hold no FK
  to bookings. Say if you want those wiped too.
- `docs/E2E-VOICE-SCENARIOS.md` and `tests/test_seed_scenarios.py` are rewritten for the new trip scenarios;
  `demo_history` is updated so the console's 60 days of demo calls include trip bookings, changes and cancels.

## Console

- Seller (Harborline) view: trips with their items (kind, supplier, supplier confirmation, status, amount).
- Supplier views (Skyline, Lumen, Roadway): their own reservations, marked "sold by Harborline · trip ABC123".
- Which tenant the console shows stays `ADMIN_TENANT_ID` (default becomes `harborline`). *Builder's call* whether a
  dev-only tenant switch is worth adding for the demo; it must still read one tenant at a time.

## Open for the builder

- Exact table/column shapes and migration (`003_trips.sql`), keeping 001/002 untouched.
- Whether `prepare_trip` caps items per call (proposed: up to 4 flights, 3 hotels, 3 cars).
- Hotel/car offer ids format (must be stable within a conversation, like `_offered` for flights).
- Tool descriptions/instructions wording so the agent reads trips back concisely enough for the ~3-minute demo.
- Tests: hop refuses without either side of the grant; no query reads two tenants; partial-failure void path;
  idempotent retry; every business rule above; seed scenario outcomes.
