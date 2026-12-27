# Rollback

How to undo changes, newest first. Git steps use the public commits on `main`. The first public commit, `8d18784`,
holds all the work up to 2026-12-26, so that part is undone per database below, not commit by commit.

## Public history rewritten for a docs clean-up (2026-12-27)

All five public commits were rewritten (docs and code comments only; authors and dates kept) and force-pushed;
specs and plans moved into `docs/specs/` and `docs/plans/`. New → old: `8d18784`←`6d50a1c`,
`c98f1d9`←`91c2f70`, `3b7a36a`←`21fc408`, `712a930`←`b3e3c05`, `276b423`←`01ce9a4`; the `deploy` tag moved with
`main` and is no longer GPG-signed.
- **Undo:** the old tips are kept locally only, as branches `backup/github-before-rewrite` (`01ce9a4`) and
  `backup/dora-web-before-rewrite` (`91c2f70`). `git push --force origin backup/github-before-rewrite:main
  backup/dora-web-before-rewrite:dora-web`, then re-point `deploy`.
- **Re-check after:** `git ls-remote origin` shows the expected tips; `uv run pytest -q` passes (code is unchanged
  apart from comments).

## Hosting: the GCP VM (H-043, 2026-12-27)

Project `travel-ai-519006`, VM `travel-voice` (e2-micro, `us-east1-b`), static IP `travel-voice-ip`, firewall rule
`allow-web`. Files in `infra/`; record in [features/FEATURE-gcp-deployment.md](features/FEATURE-gcp-deployment.md).
- **Bad release:** `infra/deploy.sh <older-ref>`; or on the VM
  `sudo ln -sfn /opt/travel-voice/releases/<old-sha> /opt/travel-voice/current && sudo systemctl restart travel-voice-gateway travel-console travel-traveller`
  (the last three releases are kept). A migration is not undone by this: restore a dump as below.
- **Bad data:** `sudo -u travel pg_restore --clean --if-exists -d travel_voice /opt/travel-voice/shared/backups/<file>.dump`
  (nightly, newest 7).
- **Take the phone off the VM:** point the Twilio number's Voice webhook back at the local tunnel
  (`https://<tunnel-host>/twiml/inbound`), or set `CALLS_ENABLED=false` in `shared/.env` and restart the gateway.
- **Remove everything (stops all cost):** `gcloud compute instances delete travel-voice --zone us-east1-b`,
  `gcloud compute addresses delete travel-voice-ip --region us-east1`, `gcloud compute firewall-rules delete allow-web`,
  then delete the uptime checks and the budget in the console. The `deploy` tag can stay (it is only a pointer).
- **Re-check after any of these:** `curl -fsS https://{dora,console,voice}.<ip>.sslip.io/health`, or for a full removal
  `gcloud compute instances list` and `gcloud compute addresses list` show nothing.

## Code

- **Nagpur ⇄ Bangkok seed (`712a930`, H-041):** `git revert 712a930`, then `uv run travel-core seed --history`.
  Seed rows and docs only; no schema change.
- **Traveller web page, accounts and booking email (PR #1, merge `3b7a36a`, H-038…H-040):**
  `git revert -m 1 3b7a36a`, then undo migration 006 below. `apps/voice-gateway` and the console keep working without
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
