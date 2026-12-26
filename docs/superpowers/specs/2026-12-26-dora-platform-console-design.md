# Dora, the platform agent, and a real platform admin console — design

Date: 2026-12-26 · Model: Claude Opus 5.5 (`claude-opus-5-5`) · Owner answers given in the session of 2026-12-26.

## Intent

Until now the console was one tenant's workspace (pinned by `ADMIN_TENANT_ID`, default Harborline), and every tenant
had its own agent (Skyline/Maya, Harborline/Theo, Lumen/Lena, Roadway/Rio). The owner's model is different:

- **We are the platform.** Our one agent, **Dora**, is the mediator/aggregator between the end customer and the
  tenants: she puts together the best mix of flights, hotels and cars for what the customer needs.
- **Tenants supply operational services** (Skyline flights, Lumen hotels, Roadway cars). They have no agents.
- **The platform admin** sees everything: all tenants, all calls (with each tenant's mentioned and booked services,
  duration, customer details), bookings, revenue, the platform's own P&L, the average P&L of all tenants, and
  Dora's performance.
- **A tenant** sees its own P&L and only the calls that mentioned or booked its services.
- **Every listing page** has a date range filter and pagination.

## Owner decisions (2026-12-26)

1. Platform P&L for the admin, plus a chart of the average P&L of all tenants; each tenant sees its own P&L.
2. Pricing: each tenant pays the platform **₹999 per month + ₹12 per call minute**. Call costs (recorded in USD) are
   converted at a fixed **₹85 per USD**.
3. One agent, **Dora**, belongs to the platform. No tenant agents "at least at the current moment".
4. Harborline is folded into the platform (it was the seller of record that already behaved like an aggregator).
5. Tenants see calls that mentioned their services or booked them.
6. The platform admin sees all calls with mentioned and booked services per tenant, call duration, customer details.
7. Do not use the attached Dora the Explorer image (Nickelodeon character); draw an original avatar instead
   (proposed in session, not objected to).
8. Per-minute billing goes to the tenants whose services were booked on the call, split evenly; calls that book
   nothing are not billed (proposed in session, not objected to; see "Billing rule" for the exact reading).
9. A tenant's view of a call: date, length, outcome, a short line about its own items and searches; never the
   caller's phone or email, never the full transcript (proposed in session, not objected to; matches BUSINESS rule 9).

## Goals

- G1. Dora is the only agent. One platform account owns the phone number, the calls, the customers and the trips.
- G2. A Platform workspace: Overview (platform P&L + average tenant P&L charts), Calls, Tenants, Bookings,
  Customers, Dora (agent performance), Write actions, System.
- G3. A Tenant workspace per tenant, opened from a switcher: Overview (own P&L), Calls (mentioned/booked only),
  Reservations, Flights (airline only).
- G4. Every listing page: from/to date filter and pagination with a total.
- G5. An original Dora avatar wherever the agent is shown.

## Non-goals

- Real tenant logins. The console keeps one shared password and is the operator's tool; the Tenant workspace is the
  operator viewing *as* the tenant (what a tenant login would see later).
- Invoices, payments to/from tenants, taxes. P&L is computed on read from the rules above.
- Changing the voice pipeline, tools or trip rules beyond the rename and greeting.
- Multiple agents, per-tenant agent settings.

## Anti-goals (would make this a failure even if it works)

- A query that reads two tenants' rows at once, or a tenant view that shows another tenant's data or the caller's
  phone/email (CONSTRAINTS #2, BUSINESS rule 9).
- P&L numbers the owner can't trace to a rule in BUSINESS.md.
- Using the Dora the Explorer artwork or a lookalike (bob haircut + pink top + purple backpack).

## Constraints that shape it

- **CONSTRAINTS #2.** Every query runs inside one tenant's RLS transaction (`tenant_tx`). Cross-tenant access is
  allowed only through the supplier hop (audited in the seller's tenant) and the platform super-admin role
  (audited). This design keeps RLS policies unchanged.
- **CONSTRAINTS #1.** Tenant identity still comes only from the dialled number → `tenant_numbers` → the platform
  account.
- **CONSTRAINTS #5.** New writes during a call (partner call rows) are fire-and-forget.
- **CONSTRAINTS #11.** All new business rules go into BUSINESS.md (owner approved above).
- **CONSTRAINTS #13.** No AI trailers in commits.
- Cosmicraft window closes 2026-12-27 20:00 IST: build in the order below so each step ships on its own.

## Approaches considered

**How the platform admin reads across tenants**

- **A. Loop per tenant (chosen).** Platform endpoints open one `tenant_tx` per tenant (the platform account and each
  supplier), run the same single-tenant SQL, and merge in Python. RLS unchanged; no new DB role. Each request that
  reads a supplier's rows writes one audit row in that supplier's tenant (`platform_reads`), which satisfies "the
  platform super-admin role, which is audited". Cost: N queries per page (N = 4 today); cross-tenant lists merge
  `offset+limit` rows from each tenant then slice. Fine at this size.
- B. A `travel_platform` DB role with BYPASSRLS and SELECT grants. One query per page, scales better, but it is a
  new bypass path in the database and every console bug becomes a cross-tenant leak. Rejected for now.
- C. Materialised cross-tenant reporting tables. Most work; stale data; no need at four tenants. Rejected.

**How a tenant sees calls that live in the platform's rows**

- **A. Partner call rows written into the supplier's tenant (chosen).** When a call that touched a supplier ends,
  the platform writes one `partner_calls` row *in that supplier's tenant*: when, how long, outcome, what Dora did
  with this supplier (searched / quoted / booked / changed / cancelled), its confirmations, traveller names. The
  tenant view reads only its own rows. Same pattern as reservations (the supplier holds its own copy).
- B. The tenant view reads the platform's `conversations` filtered by supplier. A cross-tenant read for a tenant
  view; breaks the anti-goal. Rejected.

**Folding Harborline**

- **A. Rename the seller account to the platform (chosen).** Tenant id `harborline` → `platform`, name
  `travel.voice.ai`, agent Dora. All trip machinery (supplier lists, grants, hop, service fee) keeps working as is.
- B. Make the platform a non-tenant (no `tenants` row) with its own tables. Rewrites trips, gateway and RLS.
  Rejected: same behaviour, far more change.

## The design

### 1. Dora as the platform agent (core)

- Migration `004_platform.sql`:
  - `tenants.kind text NOT NULL DEFAULT 'supplier' CHECK (kind IN ('platform','supplier'))`.
  - `tenants.agent_name`, `persona`, `voice` become nullable (suppliers have no agent).
  - `partner_calls` (supplier-owned, RLS like every tenant table):
    `tenant_id, conversation_id uuid, seller_tenant_id, started_at, ended_at, outcome, intent,
    actions text[]` (distinct hop actions with status ok, e.g. `{search,quote,book}`), `confirmations text[]`,
    `travellers text[]`, `billable boolean` (a write action succeeded at this supplier), `source text`
    (`live`/`demo`), PK `(tenant_id, conversation_id)`.
  - `platform_reads` (tenant-owned, RLS): `tenant_id, seq, at, endpoint` — one row per platform-console request
    that read this tenant's rows.
- Seed (`seed.json`): Harborline's tenant becomes `{"tenant_id": "platform", "kind": "platform", "name":
  "travel.voice.ai", "agent_name": "Dora", "voice": "aura-2-thalia-en", ...}` keeping its number, service fee
  (₹999/traveller), suppliers and trips. Suppliers' `grants` name `platform`. Skyline/Lumen/Roadway drop
  `agent_name`/`persona`/`voice`/`numbers`.
- Code: every `"harborline"` id → `"platform"` (≈94 references in code and tests); user-facing "Harborline" text →
  "travel.voice.ai"/Dora. `ToolGateway.start_conversation` refuses a tenant with no agent (`no_agent`). Inbound
  greeting becomes **"Hi, I'm Dora, your travel assistant. How can I help with your trip?"** (no company name to
  pronounce); outbound keeps the company form. `travel-core chat` defaults to `platform`.
- Skyline direct sales stay in the backend (the hop uses the same code), but no live call reaches Skyline. Tests that
  used `skyline_call` keep testing the flight backend through a fixture that gives Skyline a test agent row inside
  the test transaction.
- The hop records, per conversation, `{supplier: {actions, confirmations}}` in memory; `Conversation.close` writes one
  `partner_calls` row per supplier touched, in that supplier's tenant, via the fire-and-forget runner.

### 2. Money rules (BUSINESS.md, owner approved 2026-12-26)

All amounts INR. Day buckets in `ADMIN_TZ`.

- **Voice cost** of a call = `cost_usd × 85`.
- **Per-minute charge** of a call = `duration_seconds / 60 × ₹12` (prorated by the second), charged only when the
  call made at least one successful write (book / change / cancel) at a supplier; split evenly across the distinct
  suppliers written to on that call. Other calls are charged to no one; the platform carries their voice cost.
- **Plan fee** = ₹999 per supplier tenant per calendar month, accrued daily as `999 / days_in_month`.
- **Platform income** = plan fees + per-minute charges + platform service fees (₹999 per traveller on new trips,
  not counted when refunded). **Platform cost** = voice cost of every call. **Platform profit** = income − cost.
- **Tenant income** = what the tenant keeps from reservations created in the period: its rows in
  `travel_bookings` (fare × passengers), `travel_hotel_stays`, `travel_car_rentals`, status not `void`, net of
  refunds as recorded. **Tenant cost** = its plan fee + its share of per-minute charges. **Tenant profit** =
  income − cost.
- **Average tenant P&L** for a day = mean over supplier tenants of income, cost and profit that day.
- Supplier amounts the platform collects on a trip and passes to suppliers are not platform income.

Constants live in one place in travel-core (`billing.py`: `PLAN_FEE_MONTHLY = 99900`, `MINUTE_FEE = 1200`,
`USD_INR = 85`), read by the console.

### 3. Console structure

- A **workspace switcher** at the top of the sidebar: `Platform` (default) and one entry per supplier tenant (from
  the platform's own `travel_suppliers` rows, names read in each supplier's tenant). The route carries it:
  `#/p/overview` (platform) and `#/t/skyline/overview` (tenant). The API mirrors it: `/admin/api/platform/*` and
  `/admin/api/tenant/{tenant_id}/*`; `tenant_id` must be one of the platform's suppliers (404 otherwise), so a URL
  can never name an arbitrary tenant.
- `ADMIN_TENANT_ID` is removed; the platform account is the `tenants` row with `kind = 'platform'` (looked up once at
  startup; there is exactly one).

**Platform workspace**

| Page | Shows |
|---|---|
| Overview | Tiles: platform income, cost, profit, margin, calls, bookings, trip sales value; each with change vs previous period. Chart 1: platform income vs cost per day with a profit line. Chart 2: average tenant income / cost / profit per day. Tenants snapshot table. Live calls, needs attention (as today). |
| Calls | Every call: time, customer (name, masked phone, email), intent, outcome, **duration**, **services mentioned** (one chip per tenant) and **booked** (chip with a tick), voice cost, per-minute charge, sale value. Filters: date range, tenant (mentioned / booked), outcome, intent, direction, search. Drawer: transcript, tools, trip, a per-tenant panel (what Dora searched/quoted/booked with each tenant, confirmations, billed share) and a customer panel (contact, past calls, trips, lifetime value). |
| Tenants | One row per tenant: kind of service, plan fee, billed minutes, per-minute charges, tenant income, tenant profit, calls mentioning / booking it, reservations. Row opens that tenant's workspace. |
| Bookings | All trips the platform sold, each item labelled with its tenant and confirmation. |
| Customers | Platform customers (as today). |
| Dora | Agent performance (today's agent page, retitled): containment, conversion, latency, tool reliability, intent × outcome, plus a "by tenant served" table (calls, bookings, conversion per tenant). |
| Write actions, System | As today. System lists every tenant's row counts. |

**Tenant workspace**

| Page | Shows |
|---|---|
| Overview | Tiles: income, platform fees (plan + minutes), profit, reservations, calls mentioning / booking it. Chart: own income vs cost per day with profit line. |
| Calls | Its `partner_calls`: time, duration, outcome, what Dora did with it, its confirmations, traveller names. No transcript, phone or email. |
| Reservations | As today (its own reservations, sold by the platform or direct). |
| Flights | Airline tenants only (as today). |

### 4. Date range and pagination on every list

- One header control replaces the "last N days" select: presets Today / 7 days / 30 days / 90 days / All time, and a
  custom from–to (two `<input type="date">`). It applies to every page, charts included, and is kept in the URL
  (`from=2026-12-01&to=2026-12-26`) and in `localStorage` for the next visit.
- Every list endpoint takes `from`, `to` (YYYY-MM-DD, inclusive, local `ADMIN_TZ` days), `limit` (25/50/100) and
  `offset`, and returns `{total, items}`.
- Which date each list filters on: calls → started; bookings → created; customers → had a call or trip in range
  (All time shows everyone); reservations → created; flights → departs; write actions → created; tenants → period
  for its metrics; partner calls → started.
- One pager component under every table: "1–25 of 312", previous / next, page size. Changing a filter resets to
  page 1; the page is in the URL.
- `/calls?on=YYYY-MM-DD` (chart click-through) becomes `from=to=that day`.

### 5. Dora avatar

An original SVG drawn for this project: a round badge in the console palette, a friendly face in simple flat shapes,
a headset with a mic, and a small location pin — no bob haircut, no pink top, no backpack. Used in the sidebar
brand, the Dora page header, agent bubbles in transcripts, and the call drawer. Inline SVG symbol in `index.html`
(works in light and dark themes); no new dependency.

### 6. Demo data

`travel-core seed --history` keeps writing 60 days of calls on the platform account, and now also:
- `supplier_calls` rows for every demo call (which suppliers Dora searched, quoted, booked);
- Roadway car items on some trips (today only flights and hotels);
- the supplier-side reservations for demo trips in each supplier's own tenant (Skyline demo flights numbered
  SK900–SK999 plus their bookings, Lumen stays, Roadway rentals), all with confirmations starting `DEMO-`, and the
  matching `partner_calls` rows, so tenant P&L and tenant calls are not empty. `clear()` removes them per tenant by
  those markers and nothing else.

## Build order (each step shippable)

1. Dora + platform account: migration 004, seed, id rename, greeting, gateway refusal, tests green.
2. Billing rules + `partner_calls` written at call close + demo data for suppliers.
3. Platform workspace (switcher, API split, Overview P&L charts, Calls with services, Tenants, Dora page).
4. Tenant workspace.
5. Date range + pagination on every list.
6. Avatar; docs (BUSINESS, CONSTRAINTS note, DECISIONS, ARCHITECTURE, FLOW, CHECKLIST, HANDOVER, README,
   E2E-VOICE-SCENARIOS).

## Left to the builder

- Exact SQL for tenant income net of refunds (follow how each supplier table records cancellations and fees).
- Chart styling within the existing `charts.js` (add a line overlay to `stackedBars`, or a small `lineBars`).
- Whether `platform_reads` is written per request or per request-and-tenant (per tenant read is the requirement).
- Wording of each partner call's one-line description.

## Builder check — calls made by Claude (owner may correct)

- Platform display name `travel.voice.ai`; spoken greeting avoids the company name.
- Dora keeps the `aura-2-thalia-en` voice (Maya's; female).
- Per-minute charges are prorated by the second, not rounded up to whole minutes.
- "Booked their services" for billing = any successful book/change/cancel write at that supplier on the call.
- Customers list date filter = activity in range.
- E2E Skyline-direct scenarios (S1–S10) stay as backend tests; the phone script is rewritten for Dora only.
