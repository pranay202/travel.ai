# FEATURE: console RBAC, tenant call excerpts, traveller delivery (email + Telegram)

Spec: [`docs/superpowers/specs/2026-12-26-rbac-traveller-delivery-design.md`](../superpowers/specs/2026-12-26-rbac-traveller-delivery-design.md)
(owner decisions D1–D7, 2026-12-26). Plan with per-step status:
[`docs/superpowers/plans/2026-12-26-rbac-traveller-delivery-plan.md`](../superpowers/plans/2026-12-26-rbac-traveller-delivery-plan.md).
Built 2026-12-26 by Claude Opus 5.5 (`claude-opus-5-5`) on branch `prod`. Decisions H-034…H-037.

## Scope

Two console roles (platform admin, tenant user) with real logins; a per-tenant switch for redacted call excerpts; and
delivery of a traveller's own trip summary and call transcripts to a confirmed email and Telegram chat.

## What was built

1. **Steps 1–6 (`cc5247a`).** Migration 005 (console identity under the `console_auth` role, `partner_settings`,
   `partner_calls.excerpt`, `platform_reads.actor`, `traveller_contacts`, `traveller_messages`), `travel_core/access.py`,
   console `auth.py` and the access checks in `admin_api` / `platform_api` / `tenant_api`, Dora's three contact tools,
   excerpts at hang-up, the `delivery` package and courier, CLI `console-user` and `courier`.
2. **Step 7, console UI.** Sign-in screen (`body[data-auth]` shows only the matching screen), 401 → back to the form
   with the view cleared, signed-in line + sign-out, `X-Console: 1` on every POST/PUT (`util.apiPost/apiPut`), tenant
   users pinned to their own workspace (switcher shows only it, `#/p/…` and other tenants rewrite to its overview, no
   `/status` polling), a **Sharing** page (switch per supplier; off asks first and reports how many excerpts were
   deleted), and a tenant Calls drawer (`drawer.openPanel`, no route) with the excerpt escaped through `html```.
3. **Step 8, tests.** `apps/console/tests/test_rbac.py` (47), `packages/travel-core/tests/test_access.py` (24),
   `packages/travel-core/tests/test_delivery.py` (49): every danger in spec §4 has at least one test.

## Found and fixed along the way

- **Sidebar subtitle stayed "Platform console" for tenant users:** `$('.brand-sub')` matched the sign-in card's
  subtitle first (it comes earlier in the page). Fixed with an id. Found in the browser check.
- **Agent name blank for tenant users:** the tenant `/workspace` carries no platform details, and `setWorkspace`
  copied `agent: undefined`. Now keeps the default. Found in the browser check.
- **Telegram link opened before hang-up got no trip summary:** the courier finds the trip through the call row's
  `booking_reference`, which a verify-only call wrote only at close. `commit_contact` now writes it at once (H-036).
  Found by `test_telegram_link_works_once_and_the_token_stays_out_of_logs`.
- **Test-only:** two `TestClient`s sharing one app swapped its pool across event loops (each client now gets its own
  app); a fast test put every turn on one millisecond so the excerpt window could not tell turns apart (steps are now
  5 ms apart); a delivery test left Roadway's switch on for later modules (now cleaned up; the seed does not reset
  platform settings by design).

## How it was verified

- `uv run pytest -q` → `358 passed` (238 before). `uv run ruff check .` → `All checks passed!`; `ruff format --check`
  → all formatted. `node --check` on every console JS file → no output.
- Browser pane on a throwaway database `tv_rbac` (migrated 001–005, `seed --history`, one platform admin and one Lumen
  tenant user), console on :8769 (`.claude/launch.json` "console-rbac"): wrong password → generic error; platform
  admin → Overview, Sharing (on, off with confirm, toast); audit rows `login_ok`, `sharing_changed`; sign out →
  `/auth/me` 401; Lumen user from `#/p/customers` and `#/t/skyline/calls` → lands on `#/t/lumen/overview`; in-page
  fetches: `/tenant/skyline/calls` 404, `/platform/overview` 403, `/status` 403, `PUT /platform/sharing/lumen` 403;
  a planted excerpt containing `<b>` shows as text; Esc closes the drawer without changing the URL; dark and light,
  375 px wide with no horizontal scroll.

## Not done here (owner steps, plan steps 11–12)

- Create the Telegram bot; rotate the Gmail app password (it was pasted in chat); migrate the live database
  (`travel_voice_dora`) and create the real console users; restart gateway and console.
- The live end-to-end run (real call → code email → Telegram link → transcript; excerpts on a real hotel call) to be
  recorded in `docs/E2E-RUN-<date>-DELIVERY.md`.
