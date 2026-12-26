# FEATURE: multi-tenant trip packages (flights + hotels + cars)

**Model:** Claude Opus 5.5 (`claude-opus-5-5`), 2026-12-25. **Spec:**
`docs/superpowers/specs/2026-12-25-multi-tenant-trip-packages-design.md` (owner-approved, with the ₹999 service
fee). **Plan:** `docs/superpowers/plans/2026-12-25-multi-tenant-trip-packages.md`. **Decisions:** H-025…H-028.

## Scope

One Harborline call books, changes or cancels a New York → Paris → Rome → New York trip made of Skyline flights,
Lumen hotels and Roadway cars. Each reservation lives in its supplier's own tenant rows; Harborline keeps the trip,
the customer and the trip reference. All INR. ₹999 per traveller service fee on each new trip.

## What was built (commits on `hack/cosmicraft`, not pushed)

| Task | Commit | What |
|---|---|---|
| prior WIP | `0857ebc` | the previous session's e2e seed scenarios, plus this spec and plan |
| 1 | `aaf5b5e`, `6fb2662` | migration `003_trips.sql` (supplier contract, hotels/cars, reservations, trips, audit; RLS loop), owner decisions in CONSTRAINTS #2, BUSINESS trip rules 1–10, DECISIONS H-025…H-027, ROLLBACK |
| 2 | `c1e0605`, `2b7e3f3` | four-tenant seed (60-day daily schedule, 6 hotels, 6 cars, 6 Harborline trips), loader in three passes, all tests refitted |
| 3 | `2eeefad` | `travel/stays.py`: hotel/car search, quotes, idempotent execute (`travel_item_writes`), void, rate-plan rules |
| 4 | `d591467` | `travel/trips.py`: `TripStore` (suppliers, fee setting, trips, items, status) |
| 5 | `7c40143` | `tools/suppliers.py`: `SupplierHop`; `seller=` grant checks on flight methods; `void_booking` |
| 6 | `89b29a2` | `tools/trip_tools.py`: search hotels/cars, `prepare_trip`, commit saga, trip verification |
| 7 | `ef1980a` | change/cancel one item or the whole trip; `prepare_hotel_change`, `prepare_car_change`, `item` args |
| 8 | `a68bda8` | demo history on Harborline (seller rows only), rewritten voice script, per-scenario tests, CLI default |
| 9 | `1b8e79d` | console: sales union, trip in the call drawer, Reservations page |
| 10 | this commit | docs |

## How it was verified

- `uv run pytest -q` → **193 passed** (travel-core 159, voice-gateway 14, console 20). Started at 117.
- Review-focus cases each have a test: forged/other-call offer ids refused (`test_offer_ids_from_another_call_are_refused`),
  retry after a mid-package timeout resumes with one trip and 7 supplier rows (`test_commit_trip_retry_resumes_without_duplicates`),
  a stay across a month end counts each night (`test_stay_across_month_end_counts_each_night`), the last room taken
  between quote and commit voids earlier items and writes no trip (`test_sold_out_item_voids_earlier_items`), a
  supplier confirmation does not verify (`test_supplier_confirmation_does_not_verify`).
- `ruff check` / `ruff format --check` clean; console JS `node --check` clean; `travel-core migrate` twice on a fresh
  database → `001, 002, 003` then `nothing new`; `travel-core seed --history` on a throwaway database → `demo data
  reset`, ~2,000 calls.
- Console checked in the browser on a throwaway database: Harborline call drawer shows the trip with items and
  supplier confirmations; Lumen's Reservations shows its 5 seeded stays sold by Harborline; dark mode, 375 px, no
  console errors.

## What went wrong on the way (found by tests)

- Re-seeding left `travel_item_writes` behind, so a reused key pointed at a wiped reservation → the reset clears it.
- A retried trip commit generated a second trip reference while replayed flight legs kept the first → the reference
  is now reserved at `prepare_trip` and stored in the held quote.
- A refused package left its quote pending; a retry would have replayed the voided reservations → the quote is
  retired on refusal.
- `rate_plans` lacked `seller=`, so the hop could not call it.
- The console tests inherited `ADMIN_TENANT_ID` from the developer's `.env` → tests pin the tenant.

## Not done / not verified

- The owner's dev database (`travel_voice`) is **not** migrated or re-seeded: a gateway on the old code runs against
  it. Steps: stop gateway and console → `uv run travel-core migrate` → `uv run travel-core seed --history` → set
  `ADMIN_TENANT_ID=harborline` in `.env` → restart both.
- No real phone call on the new tools yet; no Deepgram run of the longer prompt (latency of `prepare_trip` with 7
  quotes is ~0.5 s locally; the 5 s tool timeout applies).
- A whole-trip cancellation that hits a price move mid-way leaves earlier items cancelled (no undo of a cancel).
