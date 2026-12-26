# Rollback

## 2026-12-26 — console RBAC, tenant call excerpts, traveller delivery (H-034…H-037)

- **What changed:** `cc5247a` (migration 005, `access.py`, console auth, contact tools, excerpts, delivery package),
  then the console login UI, the RBAC/access/delivery tests and these docs (commits after `c2d561b` on `prod`, not
  pushed). Migration 005 only adds things (plus a widened CHECK on `pending_confirmations.action`).
- **Undo the code:** `git revert` those commits newest first, or `git reset --hard 5d68b0c` (the design commit before
  any code) on the unpushed branch. The old console reads `ADMIN_PASSWORD`; put it back in `.env` if wanted.
- **Undo 005 on a database** (rehearse on a copy first, e.g. `tv_rbac`): drop tables `traveller_messages`,
  `traveller_contacts`, `partner_settings`, `console_audit`, `console_sessions`, `console_users`; drop columns
  `partner_calls.excerpt` and `platform_reads.actor`; drop function `console_user_tenant_check`; drop role
  `console_auth`; delete the `005_access_delivery.sql` row from `schema_migrations`; restore the CHECK on
  `pending_confirmations.action` to `('book','change','cancel')` after deleting any `contact` rows.
- **Stop sending at once without a rollback:** unset `SMTP_HOST` and `TELEGRAM_BOT_TOKEN` (or `DELIVERY=false`) and
  restart the gateway; messages stay `queued`.
- **Re-check after:** `uv run pytest -q` (238 passed before this work, 358 with it); console opens.

## 2026-12-26 — Dora platform agent + platform console (H-029…H-033)

- **What changed:** commits after `2465278` on `prod`: `dce6868` (migration 004, platform account, seed), `0694184`
  (billing, partner calls, supplier demo history), `2046e83` (console), then a docs/prompt commit. Migration 004 renames
  an existing `harborline` tenant to `platform` everywhere, deletes call records of supplier tenants, adds
  `partner_calls`, `platform_reads`, `platform_tenant()`.
- **Before migrating a database you care about:** `pg_dump -Fc "$DATABASE_URL" > before-004.dump`. 004 is not
  reversible in SQL (the fold and the deleted supplier calls); restore with
  `pg_restore --clean --if-exists -d "$DATABASE_URL" before-004.dump`.
- **Undo the code:** `git revert` the commits above (newest first) or `git reset --hard 2465278` on an unpushed branch.
  The old code expects tenant `harborline` and `ADMIN_TENANT_ID`; after reverting, restore the dump (or drop and
  re-create the database, `migrate`, `seed`), and put `ADMIN_TENANT_ID=harborline` back in `.env`.
- **Re-check after:** `uv run pytest -q` (193 passed on `2465278`), console opens on Harborline.

## 2026-12-22 — history rewrite to drop AI co-author trailers (CONSTRAINTS #13)

- **What changed:** commits c09fc24 and 07b5673 on `docs/hackathon-architecture` were rewritten with
  `git filter-branch --msg-filter` to remove `Co-Authored-By: Claude …` lines (author dates kept), then force-pushed
  to the open PR pranay202/travel.voice.ai#1. `main` (557460c) had no trailer and was not touched.
- **Undo:** the old tip is kept locally as `backup/pre-attribution-rewrite` (07b5673).
  `git switch docs/hackathon-architecture && git reset --hard backup/pre-attribution-rewrite && git push --force-with-lease`
- **Re-check after:** `git log --format=%B origin/main..HEAD | grep -ci 'co-authored-by: claude'` and the PR's
  commit list on GitHub.

## 2026-12-24 — admin console + demo data (travel-mcp)

- **What changed:** new files in `apps/travel-mcp` (`admin_api.py`, `demo_seed.py`, `sql/003_calls.sql`,
  `admin_static/**`, `tests/test_admin_api.py`), small edits to `server.py`. Local DB got three new tables and demo rows.
- **Undo the data:** `cd apps/travel-mcp && uv run python -m travel_mcp.demo_seed --clear`. Full restore: the pre-seed
  dump was saved to the Claude session scratchpad as `pride_travels_before_demo.dump` (temporary; may be gone) →
  `pg_restore --clean -d "$DATABASE_URL" <file>`. Tables only: `DROP TABLE tool_calls, call_turns, calls;`.
- **Undo the code:** revert the console commit; `server.py` returns to the MCP + `/health` only.
- **Re-check after:** `uv run pytest -q` in both apps; `curl 127.0.0.1:8765/health`.

## 2026-12-24 — PR #2 merge and the one-database restructure (H-022)

- **What changed:** merge commit `1d2043e` brought in PR pranay202/travel.voice.ai#2 (`travel-core/`). The restructure
  is the next commit on `hack/cosmicraft` (`refactor: one core and one database…`, not pushed): `travel-core/` → `packages/travel-core/`, `apps/travel-mcp/` → `apps/console/`, root
  `pyproject.toml` + `uv.lock` + `conftest.py`, deleted voice-gateway `tools/`, `travel/`, `agent_config.py`,
  `call_log.py` and console `tools.py`, `db.py`, `ingest_api.py`, `demo_seed.py`, `sql/`.
- **Backup of the work that was uncommitted before the merge** (console, call records, docs): local ref
  `refs/backup/pre-pr2-merge` (a commit whose tree is that working tree; `.env` files were never in it and are untouched).
- **Undo the restructure, keep the merge:** `git reset --hard 1d2043e` (the merge commit), then
  `git checkout refs/backup/pre-pr2-merge -- . && git reset` restores the pre-merge working files, uncommitted as before.
- **Undo the merge too:** `git reset --hard 20801b3`, then `git checkout refs/backup/pre-pr2-merge -- .` and
  `git reset` (unstage). Nothing was pushed.
- **Data:** the unified schema lives in a **new** database (`DATABASE_URL`, e.g. `travel_voice`). The old
  `pride_travels` database was not touched; pointing `apps/console/.env` back at it needs the old code above.
- **Re-check after:** `uv run pytest -q` (new layout) or the old per-app `uv run pytest -q` (old layout).

## 2026-12-24 — one root `.env` (H-023)

- **What changed locally (not in git):** `apps/voice-gateway/.env` and `apps/console/.env` were merged into a new root
  `.env` and renamed to `.env.merged-into-root` (gitignored). A new local database `travel_voice` was created; the
  old `pride_travels` database was not touched.
- **Undo:** rename the two files back to `.env`, delete the root `.env`, and revert the H-023 commit. To remove the
  database: `dropdb travel_voice` (destroys its data).

## 2026-12-25 — multi-tenant trip packages (plan `docs/superpowers/plans/2026-12-25-multi-tenant-trip-packages.md`)

- **What changes:** migration `003_trips.sql` (new tables, `tenants.service_fee_per_traveller`, two
  `travel_bookings` columns, `'void'` booking status), a rebuilt `seed.json`, new `travel/stays.py`, `travel/trips.py`,
  `tools/suppliers.py`, `tools/trip_tools.py`, gateway/console changes, refitted tests. All 14 commits
  (`0857ebc..5d9d8e3` and later) live on branch **`prod`** (not pushed). `hack/cosmicraft` was moved back to
  `5ba06a4` (= `origin/hack/cosmicraft`) by owner choice on 2026-12-25; it holds none of this work.
- **Undo the code:** on `prod`, `git reset --hard 5ba06a4` (the last commit before the e2e-seed and trip work), or
  revert the trip commits one by one. To bring the work back onto `hack/cosmicraft`: `git branch -f hack/cosmicraft
  prod` (while not on it).
- **Undo the schema** on a database that ran 003:
  `DROP TABLE travel_trip_items, travel_trip_travellers, travel_trips, travel_car_rentals, travel_hotel_stays,
  travel_cars, travel_hotels, travel_rate_plans, supplier_calls, partner_grants, travel_suppliers;
  UPDATE travel_bookings SET status = 'cancelled' WHERE status = 'void';
  ALTER TABLE travel_bookings DROP COLUMN seller_tenant_id, DROP COLUMN seller_reference,
  DROP CONSTRAINT travel_bookings_status_check, ADD CONSTRAINT travel_bookings_status_check
  CHECK (status IN ('confirmed', 'cancelled'));
  ALTER TABLE tenants DROP COLUMN service_fee_per_traveller; DELETE FROM schema_migrations WHERE name = '003_trips.sql';`
- **Re-seed after:** `uv run travel-core seed --history` with the old code; the four-tenant data is replaced by the
  old two tenants (lumen/roadway tenant rows stay but are unused).
- **Re-check after:** `uv run pytest -q` (117 passed before this work), `uv run travel-core migrate` → `nothing new`.
