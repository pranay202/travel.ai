# FEATURE: Dora, the platform agent, and the platform console

Spec: [`docs/superpowers/specs/2026-12-26-dora-platform-console-design.md`](../superpowers/specs/2026-12-26-dora-platform-console-design.md)
(owner answers 2026-12-26). Built 2026-12-26 by Claude Opus 5.5 (`claude-opus-5-5`), inline from the spec's build
order, on branch `prod`. Decisions H-029…H-033.

## Scope

We are the platform; Dora is its one agent; tenants (Skyline, Lumen, Roadway) supply flights, hotels and cars and have
no agent. The platform admin sees all tenants, calls, bookings, customers, the platform P&L, the average tenant P&L
and Dora's performance; a tenant sees its own P&L and only the calls that mentioned or booked it. Every list has a
date range and pagination. Owner extra (session request): remove stale data and seeds; test the whole build as a voice
call with transcript.

## What was built, step by step

1. **Platform account (`dce6868`).** Migration 004: `tenants.kind`, nullable agent fields, Harborline → `platform` fold
   (FK triggers off for the move), supplier call records deleted, `partner_calls`, `platform_reads`. Seed: platform
   account with Dora (`aura-2-thalia-en`), suppliers without agent/number, Skyline's direct bookings turned into
   flight-only platform trips with the same references, an "About us" policy. Gateway refuses a tenant without an
   agent (`NoAgent`). Greeting "Hi, I'm Dora, your travel assistant…". `lookup_policy` reads supplier policies through
   the hop. Direct-sale backend tests run on a test-only `skyline_direct` fixture.
2. **Money and partner calls (`0694184`).** `travel_core/billing.py` (₹999/month, ₹12/min, ₹85/USD; even split over
   suppliers written to; nothing billed when nothing was written). At hang-up one `partner_calls` row per touched
   supplier, in that supplier's tenant, with its minute share. Write results keep the supplier's `fee`. Demo history
   writes each supplier's side (SK9xx flights with no seats, `DEMO-` reservations and writes, partner calls,
   supplier_calls on the platform) and Roadway cars on some trips.
3. **Console (`2046e83`).** API split into `admin_api` (core), `money`, `platform_api`, `tenant_api`; `Reader` keeps
   one tenant per transaction and audits supplier reads; `platform_tenant()` replaces `ADMIN_TENANT_ID`. UI: workspace
   switcher, `#/p/…` and `#/t/<id>/…` routes, platform overview with two P&L charts (`pnlChart`), calls with tenant
   chips, tenants page, bookings labelled per tenant, Dora page with "tenants served", tenant overview / calls /
   reservations / flights, one `list.js` helper (date range, filters, pager, CSV) for every list, original Dora avatar.
4. **Live run fixes + docs.** Prompt carries today's date and the landing-day rule; `lookup_policy` keeps every match.
   Docs: BUSINESS (platform model, money rules), CONSTRAINTS #2 note, DECISIONS, ARCHITECTURE, FLOW H9, CHECKLIST,
   ROLLBACK, E2E-VOICE-SCENARIOS (Dora only), E2E-RUN-2026-12-26-DORA, README (top).

## What did not work first time

- 004's first draft renamed tenants under FORCE RLS by lifting FORCE; the composite FKs (no ON UPDATE CASCADE) broke
  instead. Fixed by running the fold with `session_replication_role = replica` (superuser) and rehearsed on a copy of
  the dev DB.
- `SupplierHop.call(…, kind=…)` collided with its own `kind` parameter → the backend argument is `item_kind`.
- A policy fan-out made every supplier "mentioned" on every policy question → policy look-ups never count as mentions.
- Demo stories only touched Lumen/Roadway on booked calls → quote-only calls now sometimes search hotels / cars.
- The first live call refused "January 10th" (no date in the prompt); see E2E-RUN-2026-12-26-DORA.md for all three
  findings.

## Verification (2026-12-26)

- `uv run pytest -q` → 238 passed (travel-core 181, voice-gateway 14, console 43); `ruff check` clean; formatted.
- Migrations: rehearsal copy of the dev DB → `applied: 003_trips.sql, 004_platform.sql`, second run `nothing new`;
  `seed --history` → 64 customers, 451 trips, 2,063 calls.
- Browser (rehearsal console :8767): platform overview tiles and both charts, calls with chips, call drawer (tenants
  and customer panels), tenant overview and calls (no phone/email/transcript), pager (26–50 of 72, page in URL), date
  preset (URL rewritten, page 1), 375 px with no page-level horizontal scroll; no console errors.
- Live agent: three calls through the real Deepgram Voice Agent (`travel-core chat`): new 3-part trip, airline-cancelled
  flight rebooked free, hotel policy. Transcripts and checks in [E2E-RUN-2026-12-26-DORA.md](../E2E-RUN-2026-12-26-DORA.md).
- Not verified: a real Twilio phone call on Dora; the dev DB `travel_voice` is not migrated yet (owner step).
