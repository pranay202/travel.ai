# Rollback

How to undo changes, newest first. Git steps use the public commits on `main`. The first public commit, `6d50a1c`,
holds all the work up to 2026-12-26, so that part is undone per database below, not commit by commit.

## Code

- **Nagpur ⇄ Bangkok seed (`b3e3c05`, H-041):** `git revert b3e3c05`, then `uv run travel-core seed --history`.
  Seed rows and docs only; no schema change.
- **Traveller web page, accounts and booking email (PR #1, merge `21fc408`, H-038…H-040):**
  `git revert -m 1 21fc408`, then undo migration 006 below. `apps/voice-gateway` and the console keep working without
  it; the phone path never depended on `apps/traveller`.
- **Re-check after either:** `uv run pytest -q` and `uv run ruff check .` (CHECKLIST.md has the expected counts).

## Databases

Take a dump before migrating any database you care about: `pg_dump -Fc "$DATABASE_URL" > before-NNN.dump`, and
restore with `pg_restore --clean --if-exists -d "$DATABASE_URL" before-NNN.dump`. That is the only undo for 004 and 006.

### 006 — traveller accounts (H-039)
Adds role `traveller_auth`, tables `traveller_accounts`, `traveller_login_codes`, `traveller_sessions`, a
`reference` column and a wider `kind` CHECK on `traveller_messages`, and three indexes. Restore the pre-006 dump (the
local dev database has `backups/travel_voice-before-006.dump`).

### 005 — console RBAC, call excerpts, traveller delivery (H-034…H-037)
Migration 005 only adds things (plus a widened CHECK on `pending_confirmations.action`).
- **Undo 005 on a database** (rehearse on a copy first, e.g. `tv_rbac`): drop tables `traveller_messages`,
  `traveller_contacts`, `partner_settings`, `console_audit`, `console_sessions`, `console_users`; drop columns
  `partner_calls.excerpt` and `platform_reads.actor`; drop function `console_user_tenant_check`; drop role
  `console_auth`; delete the `005_access_delivery.sql` row from `schema_migrations`; restore the CHECK on
  `pending_confirmations.action` to `('book','change','cancel')` after deleting any `contact` rows.
- **Stop sending at once without a rollback:** unset `SMTP_HOST` and `TELEGRAM_BOT_TOKEN` (or `DELIVERY=false`) and
  restart the gateway; messages stay `queued`.

### 004 — platform account and Dora (H-029…H-033)
Renames an existing `harborline` tenant to `platform`, deletes call records of supplier tenants, adds
`partner_calls`, `platform_reads`, `platform_tenant()`.
- **Before migrating a database you care about:** `pg_dump -Fc "$DATABASE_URL" > before-004.dump`. 004 is not
  reversible in SQL (the fold and the deleted supplier calls); restore with
  `pg_restore --clean --if-exists -d "$DATABASE_URL" before-004.dump`.

### 003 — multi-tenant trips (H-025…H-028)
- **Undo the schema** on a database that ran 003:
  `DROP TABLE travel_trip_items, travel_trip_travellers, travel_trips, travel_car_rentals, travel_hotel_stays,
  travel_cars, travel_hotels, travel_rate_plans, supplier_calls, partner_grants, travel_suppliers;
  UPDATE travel_bookings SET status = 'cancelled' WHERE status = 'void';
  ALTER TABLE travel_bookings DROP COLUMN seller_tenant_id, DROP COLUMN seller_reference,
  DROP CONSTRAINT travel_bookings_status_check, ADD CONSTRAINT travel_bookings_status_check
  CHECK (status IN ('confirmed', 'cancelled'));
  ALTER TABLE tenants DROP COLUMN service_fee_per_traveller; DELETE FROM schema_migrations WHERE name = '003_trips.sql';`
