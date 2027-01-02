# Done checklist

Run from the repo root. Report real output, not "looks fine".

## Diagrams (`docs/diagrams/`)

| Check | Command | Expected |
|---|---|---|
| Build + label-fit check | `python3 docs/diagrams/build_diagrams.py` | `built 6 diagrams in …/docs/diagrams (0 warnings)`, exit 0 (any `WARN` line = a label may overflow its box) |
| Visual check | open each `docs/diagrams/NN-*.html` in a browser | no arrow crosses a title or label, no clipped text |

All six diagrams are drawn by `build_diagrams.py` (stdlib Python, explicit coordinates). Edit the diagram's
function there and rebuild; never hand-edit the generated `.svg` / `.html`. They are drawn from the code: when a
migration, an app route, a role or a hosting piece changes, update the matching diagram (01 shape, 02 call steps,
03 roles/tables, 04 console pages, 05 money, 06 ERD) in the same change. Headless render for a quick look:
`google-chrome --headless=new --screenshot=out.png --window-size=W,H file://$PWD/docs/diagrams/NN-name.svg`
(W,H from the SVG's `viewBox`).

## Before each hackathon submission (DUAL-SUBMISSION-PLAN.md §2)

| Check | Command / place | Expected |
|---|---|---|
| Cosmicraft tag exists and is what Unstop links to | `git tag -l 'cosmicraft-*'` | `cosmicraft-start`, `cosmicraft-submission`; Unstop link ends `/tree/cosmicraft-submission` |
| Licence detected | GitHub repo page, About section | shows "MIT license" |
| Public links | open repo, deployment and video links in a private window | all load without login (console password only for the Twilio outbound trigger) |
| Spend guards | Twilio console: Usage triggers, Geo permissions | triggers at $10/$25/$40; outbound allowed only to the planned countries |
| Kill switch | set `CALLS_ENABLED=false`, restart, try a call | call rejected with the apology line |
| Videos | YouTube | public, < 3 min, no copyrighted music |

## Implementation phase (uv workspace, from the repo root)

Postgres binaries must be on PATH for the throwaway test database (here: `export PATH=/usr/lib/postgresql/18/bin:$PATH`),
or set `TEST_DATABASE_URL` to an empty database.

| Check | Command | Expected |
|---|---|---|
| Install | `uv sync` | exits 0; one `.venv` and `uv.lock` at the root |
| Config | `cp .env.example .env` (once), fill in | one `.env` at the root; no `.env` inside `apps/*` |
| All tests | `uv run pytest -q` | `425 passed` (2026-12-27, traveller web page + the Nagpur ⇄ Bangkok seed: travel-core 272, voice-gateway 14, console 92, traveller 47); one Starlette `httpx` deprecation warning. Every danger in the RBAC/delivery spec §4 has a test in `test_rbac.py`, `test_access.py` or `test_delivery.py` |
| Lint | `uv run ruff check .` | `All checks passed!` |
| Format | `uv run ruff format --check packages apps` | `N files already formatted` |
| Console JS | `for f in apps/console/src/travel_console/admin_static/js/*.js apps/console/src/travel_console/admin_static/js/views/*.js; do node --check $f; done` | no output |
| Traveller JS | `for f in apps/traveller/src/traveller_web/static/js/*.js; do node --input-type=module --check < $f; done` | no output |
| Migrations idempotent | `uv run travel-core migrate` twice on one database | fresh: `applied: 001_schema.sql, 002_unified.sql, 003_trips.sql, 004_platform.sql, 005_access_delivery.sql, 006_traveller_accounts.sql`, then `applied: nothing new` |
| Console logins | `uv run travel-core console-user add --email <you> --role platform_admin --tenant platform` (hidden prompt, or `CONSOLE_USER_PASSWORD`), then `uv run travel-core console-user list` | `added <you> as platform_admin of platform`; list shows it `active`. `--role tenant_user --tenant platform` is refused by the database trigger |
| Courier config | gateway log at start | `traveller delivery on: email=True telegram=…` when `SMTP_HOST` / `TELEGRAM_BOT_TOKEN` are set; `DELIVERY_ALLOWLIST` set while testing |
| Demo data | `uv run travel-core seed --history` | `demo data reset` and `demo history: {'customers': 64, 'trips': ~450, 'calls': ~2000, ...}` (platform calls and trips, plus each supplier's `DEMO-` reservations, SK9xx flights and demo partner calls) |
| Gateway up | `uv run voice-gateway`, `curl 127.0.0.1:8010/health` | `{"status":"ok",...,"max_concurrent_calls":2}`; unsigned `POST /twiml/inbound` → 403 |
| Traveller page | `uv run traveller`, open `http://127.0.0.1:8020/` (uses Deepgram credit; needs `SMTP_*`, and your address in `DELIVERY_ALLOWLIST` if that is set): sign in with the emailed code, start with a suggestion, press a fare, say who travels, type "yes" | greeting by name; Flights card; "Ready to book" card with the total; "You're booked" card with a 6-character reference; End conversation works at any scroll position; an email "Booking confirmed …" within about 10 seconds, before the conversation ends; the trip under "Your trips"; console Bookings shows channel "Web page" and "Sent"; light, dark and 375 px without sideways scroll |
| Console UI | `uv run console`, open `http://127.0.0.1:8765/admin/`: Platform → Overview, Calls, Tenants, Bookings, Customers, Dora, Write actions, System + one booked call drawer; light and dark | sidebar shows Dora's avatar and "Platform · travel.voice.ai"; both P&L charts draw; calls show tenant chips; the drawer has "Tenants on this call" and "Customer"; changing the date range rewrites `from`/`to` in the URL and resets to page 1; pager shows "1–25 of N"; browser console has no errors; no page-level horizontal scroll at 375 px |
| Console sign-in (RBAC) | signed out: `/admin/` shows only the sign-in form; wrong password → "Email or password not accepted."; platform admin → System → Sharing switches (off asks first, toast says how many excerpts were deleted); tenant user → only its own workspace, `#/p/overview` and `#/t/<other>/…` land on its own overview, a call row opens a drawer with the excerpt only while sharing is on; Sign out → `/admin/api/auth/me` 401 | as described; light, dark and 375 px; console errors only from deliberate 401/403/404 probes |
| Console as a tenant | switch the workspace to Lumen (then Roadway, Skyline) | Overview: own income / platform fees / profit; Calls: partner rows with no phone, email or transcript; Reservations: each sold by the platform; Flights only for Skyline |
| Live agent E2E | `uv run travel-core chat` (uses Deepgram credit), book a 3-part trip, then `seed` to reset | greeting "Hi, I'm Dora, your travel assistant…"; read-back with the ₹999 × travellers fee; a 6-character trip reference; one billable `partner_calls` row per tenant (see E2E-RUN-2026-12-26-DORA.md) |
| Deploy (VM) | `infra/deploy.sh deploy` | ends `health :8010 ok`, `health :8765 ok`, `health :8020 ok`, `== deployed <sha>` |
| VM services | on the VM: `systemctl is-active travel-voice-gateway travel-console travel-traveller caddy postgresql` | 5× `active` |
| Public health | `for h in dora console voice; do curl -s -o /dev/null -w "$h %{http_code}\n" https://$h.34-75-118-95.sslip.io/health; done` | `dora 200`, `console 200`, `voice 200` |
| Public webhook guard | `curl -s -o /dev/null -w %{http_code} -X POST https://voice.34-75-118-95.sslip.io/twiml/inbound` | `403` |

- Before a demo: `uv run travel-core seed --history` (dates are relative to today).
- Simulator text-mode suite in CI must pass before merge (not built yet).
- Tenant isolation: covered by `test_row_level_security_covers_every_tenant_table`, `test_a_url_can_only_name_one_of_the_platforms_suppliers`,
  `test_tenant_calls_are_its_partner_rows_only`, `test_platform_reads_of_a_supplier_are_audited`,
  `test_dialled_number_resolves_to_its_tenant_only`, `test_new_tables_force_rls`, and the supplier hop
  (`tests/test_suppliers.py`: both halves of the grant, audit row, seller sees only what it sold;
  `test_offer_ids_from_another_call_are_refused`).
