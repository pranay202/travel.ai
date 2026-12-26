# FEATURE: end-to-end seed data and voice test script

**Scope (2026-12-25, owner request):** fill the seed so every call path can be tested on a real phone call, and give
a scenario list to run. Model: Claude Opus 5.5 (`claude-opus-5-5`).

**What changed**
- `travel/seed.json` (Skyline only): 18 flights, 7 bookings, 5 policies added. Existing records untouched, because
  tests pin them (BRV4K2, QTX7M9, HBL3W8, the DEL→BLR / BOM→DXB options). New routes avoid DEL→BLR and BOM→DXB for
  that reason; all new flights are day ≤ 7 (demo history starts day 8; SK9xx stays reserved for it).
- `travel/mock.py` `_seed_tenant`: optional `status`/`status_reason` per flight and `status` per booking, so the seed
  can start with an airline-cancelled flight (ZHT5N8), a delayed one (SK605) and a cancelled booking (CXL9P4).
  Defaults equal the schema defaults, so older seed entries load as before.
- Harborline untouched: its number is a placeholder and a console test pins its one booking.

**Tried / fixed:** first run broke two tests. A family named Rao clashed with a test counting passengers named Rao
(renamed to Menon). `test_demo_history_is_removable_and_spares_the_seed` hardcoded 2 seed bookings; it now counts
Skyline's bookings in seed.json.

**Verified:** `tests/test_seed_scenarios.py` (7 tests) asserts each scenario's outcome and amounts as written in
[E2E-VOICE-SCENARIOS.md](../E2E-VOICE-SCENARIOS.md). Full suite 117 passed, ruff clean. Local DB re-seeded.
Not verified: the scenarios on a real Twilio call.
