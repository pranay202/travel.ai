# Plan: console RBAC, tenant call excerpts, traveller delivery (email + Telegram)

Date: 2026-12-26 · Author: Claude Opus 5.5 (`claude-opus-5-5`) · Branch: `prod` (base `cebc821`)
Design: [../specs/2026-12-26-rbac-traveller-delivery-design.md](../specs/2026-12-26-rbac-traveller-delivery-design.md)

**Status: part-built, nothing committed.** Steps 1–6 are written; the existing console and gateway test files pass
(73 passed). Steps 7–13 are still to do. **Don't restart the console on this code before step 7 is done**: the API now
needs a session cookie, and the current UI has no login form, so the console would show errors.

## Owner decisions this plan builds (2026-12-26)

| # | Decision |
|---|---|
| D1 | No role split for hackathon scope: two console roles, `platform_admin` and `tenant_user`. |
| D2 | Travellers get booking info, call transcripts and trip info over email and Telegram, in their own scope only. Dora asks for an email and a Telegram phone number and confirms them on the call. |
| D3 | Tenants may see a redacted excerpt of the calls that touched their services, only when the platform admin turns it on for that tenant (default off). |
| D4 | Telegram is linked by a one-time deep link sent to a confirmed email (no share-contact flow). |
| D5 | An email counts as confirmed only after spelled read-back + yes **and** the caller reads back a 6-character code from the first email, which carries no trip data. |
| D6 | Transcripts are sent only for calls that end after the contact was confirmed. |
| D7 | `DELIVERY_ALLOWLIST` (owner's address only while testing). Any other address is stored as `suppressed` and never sent. Already set in `.env`. |

## Who sees what

| Data | Platform admin | Tenant user | Traveller |
|---|---|---|---|
| Platform pages (P&L, all calls, customers, Dora, system) | ✅ | ❌ 403 | ❌ |
| A supplier's workspace | ✅ any (audited with actor) | ✅ own only; any other id → 404 | ❌ |
| Transcripts | ✅ (redacted) | ❌ | ✅ own calls after their contact was confirmed (redacted) |
| Call excerpt for a tenant | ✅ sets the switch | ✅ own calls only, only while switched on | ❌ |
| Caller phone / email / Telegram | ✅ | ❌ never | own only |
| Trip summary | ✅ | own reservations only | ✅ own trip |
| Sharing switch | ✅ | ❌ | ❌ |

---

## Built so far (uncommitted)

### Step 1 — Schema: `migrations/005_access_delivery.sql` ✅
- `console_auth` DB role, separate from `travel_app`: `console_users` (forced RLS with a policy only for
  console_auth; a trigger keeps role and tenant kind consistent), `console_sessions` (SHA-256 of token only),
  `console_audit`. `travel_app` has no grant on any of these.
- `platform_reads.actor`, `partner_settings` (per-supplier `share_excerpts`), `partner_calls.excerpt`.
- `traveller_contacts`, `traveller_messages` (outbox with a unique `dedupe_key`), all under RLS.
- `pending_confirmations.action` now also allows `contact`.
- Seed and demo-history clean-up now delete contacts and messages before customers (`travel/mock.py`,
  `demo_history.py`).

### Step 2 — Identity core: `travel_core/access.py` ✅
scrypt hashes (N=2^14), 12-character minimum, sessions (12 h absolute, 2 h idle), lockout after 5 failures for
15 min, dummy hash for unknown emails, failures committed before they are raised, disable/password change revoke
sessions, every request re-reads the user row.

### Step 3 — Console enforcement ✅
- `apps/console/.../auth.py`: `/admin/api/auth/login|logout|me`, an `HttpOnly` + `SameSite=Strict` cookie on
  `Path=/admin`, `Secure` over https or with `CONSOLE_SECURE_COOKIES=1`, CSRF header `X-Console: 1` plus an Origin
  check, and a per-address limit of 20 failed logins per 10 min.
- `admin_api.Reader` takes the principal: a tenant user can only open their own tenant (404 otherwise, even for real
  suppliers), and `platform_reads` gets the actor. `/workspace` is reduced for tenant users; `/status` is
  platform-only.
- `platform_api`: the whole router needs `require_platform`. `GET /sharing` and `PUT /sharing/{id}`: switching off
  purges excerpts and writes an audit row.
- `tenant_api`: shows `excerpt` only while the switch is on (a second check on top of the purge).
- `server.py`: `ADMIN_PASSWORD` removed; `X-Frame-Options`, `nosniff` and `no-referrer` headers;
  `Cache-Control: no-store` on the API; `/docs` and `/openapi.json` off.

### Step 4 — Dora's contact tools ✅
- `tools/definitions.py`: `save_contact`, `commit_contact`, `confirm_contact_code`.
- `tools/gateway.py`: these need a known customer; the customer is bound into the quote; they use the same consent
  guard as book/change/cancel; the tool args `email`, `telegram_phone` and `code` are dropped from the audit.
- `voice/settings.py`: a prompt rule for offering, spelling back and confirming contacts.
- `tools/text.py`: `redact()` now also masks spoken emails ("john dot smith at gmail dot com", spelled letters),
  only when the last part is a known TLD.

### Step 5 — Excerpts at hang-up ✅
`SupplierHop.touched_at` records when each hop ran. `calls.excerpt_for` takes the caller turn before and the agent
turn after each hop to that supplier, skips turns within 20 s of a contact tool and anything masked, and caps at
12 turns × 300 chars. The result is written into the supplier's own `partner_calls` row only while the switch is on.

### Step 6 — Delivery ✅
- `delivery/contacts.py`: strict email pattern (no CR/LF), E.164 phone numbers, spelling, codes from
  `REFERENCE_ALPHABET`, hashes tied to the contact.
- `delivery/store.py`:
  - `save` (at most 3 code emails per address per day, and a notice to existing verified contacts)
  - `confirm_code` (5 tries, 24 h; a wrong code counts against every live code of that customer)
  - `issue_telegram_links`
  - `after_call` (transcript, plus a trip summary after a write)
  - claim / scope check / mark sent; message bodies are scrubbed after send.
- `delivery/courier.py`:
  - plain-text SMTP in a worker thread
  - Telegram long poll with `/start <token>` and `/stop`, private chats only, no `parse_mode`
  - allowlist
  - httpx loggers held at WARNING (the bot token is in every URL); errors recorded by type only.
- `voice_gateway/main.py` starts the courier when configured (`DELIVERY=false` turns it off).
- CLI: `travel-core console-user add|disable|enable|password|list` and `travel-core courier`.
- `travel-core` now depends on `httpx` (already in the lockfile).

---

## To do

Steps 7–10 done 2026-12-26 (Claude Opus 5.5); record in `docs/features/FEATURE-rbac-traveller-delivery.md`.
Steps 11–12 are the owner's; step 13 commits.

### Step 7 — Console UI (must land with steps 1–6) ✅
Files: `admin_static/index.html`, `js/util.js`, `js/app.js`, `js/views/tenant.js`, `js/views/platform.js`,
`js/views/calls.js`, `app.css`.
- [x] Login form (email, password); on boot call `GET /auth/me`. A 401 from any API call goes back to the form.
- [x] `util.js`: send `X-Console: 1` on every POST/PUT, and add `apiPost`/`apiPut` helpers.
- [x] Sign-out button (POST `/auth/logout`) and a "signed in as …" line.
- [x] Tenant user: switcher shows only their tenant, no Platform option, no `/status` polling, `#/p/...` routes
  redirect to their tenant.
- [x] Platform admin: a "Sharing" page listing suppliers with an on/off switch. Turning it off asks for confirmation
  and says excerpts already shared will be deleted.
- [x] Tenant Calls drawer: an "Excerpt" block when `excerpts` is true (escape the text; no innerHTML of call text).
- [x] Check in the browser pane: both roles, light and dark, mobile width.

### Step 8 — Tests (new files; each danger from spec §4 gets a test) ✅ (47 + 24 + 49)
`apps/console/tests/test_rbac.py`
- [x] Tenant user: `/tenant/<other supplier>/*` → 404 (all routes), `/tenant/platform/*` → 404, `/platform/*` → 403
  (every route, including `/platform/calls/{id}` and `/sharing`), `/status` → 403.
- [x] Tenant user `/workspace` holds only their tenant and no numbers, models or greeting.
- [x] Platform admin reading a supplier writes `platform_reads.actor`; a tenant user reading their own data writes no
  `platform_reads` row.
- [x] No cookie, a garbage cookie, an expired session, an idle session, a revoked session (logout) or a disabled user
  → 401. A password change ends old sessions.
- [x] Lockout: 5 bad passwords → the right password is refused until `locked_until` passes; an unknown email gives the
  same 401 body; failed attempts are recorded in `console_audit`.
- [x] 21st failed login from one address → 429; successful logins don't count.
- [x] `PUT /sharing` without `X-Console` → 403; with a foreign `Origin` → 403; as a tenant user → 403.
- [x] Cookie flags: `HttpOnly`, `SameSite=Strict`, `Path=/admin`; `Secure` with `CONSOLE_SECURE_COOKIES=1`.
- [x] Security headers present; `/openapi.json` → 404.
- [x] Excerpts: off → the field is absent; on → a new call writes an excerpt with no email or 8+ digit run, only from
  that supplier's hops, nothing near the contact tools; off again → purged (count returned) and hidden.

`packages/travel-core/tests/test_access.py`
- [x] Hash round trip, wrong password, malformed hash, short password refused.
- [x] Trigger: a `tenant_user` on `platform` and a `platform_admin` on `skyline` are both refused.
- [x] As `travel_app`: `SELECT` on `console_users`, `console_sessions` and `console_audit` → permission denied.
- [x] Only the token hash is stored (the raw token is not in the table).

`packages/travel-core/tests/test_delivery.py`
- [x] `normalize_email`: CR/LF, spaces, `..`, missing TLD, 255+ chars are refused; case is lowered.
  `normalize_phone`: no `+` / country code refused; `00` prefix accepted.
- [x] `redact` spoken-email cases (positive and "nine dot thirty" negative).
- [x] `save_contact` before verification → `not_verified`; commit without a clear yes → `not_confirmed`; verifying a
  different trip between prepare and commit → refused.
- [x] Code: wrong ×5 → `locked`; expired → refused; one customer's code does not confirm another customer's contact;
  a 4th code email to one address within 24 h → `too_many_codes`.
- [x] Before the code is confirmed only a `verify_code` message exists (no trip data); after it, a trip summary and,
  with a bot configured, a Telegram link email.
- [x] `after_call`: no transcript for contacts verified after the call ended; another customer's trip reference is
  never summarised; running `close()` twice queues one message (dedupe).
- [x] New contact on a customer with a verified contact → a `contact_added` notice to the old one, showing a masked
  address.
- [x] Courier with a fake sender: allowlist → `suppressed`; revoked contact → `suppressed`; failure → backoff, then
  `failed` after 5; body scrubbed after send; a SMTP mock checks the headers (`To` is exactly the address).
- [x] Telegram with `httpx.MockTransport`: valid `/start` links once (replay → generic reply); expired token refused;
  group chat ignored; `/stop` revokes; the bot token never appears in captured logs.
- [x] A supplier's `partner_calls` and the tenant API never contain the traveller's email or phone.
- [x] Tools list (`test_session` / settings) includes the three new tools; `_redact_args` drops `telegram_phone` and
  `code`.

### Step 9 — Full checks ✅ (358 passed, lint and format clean)
- [x] `PATH=/usr/lib/postgresql/18/bin:$PATH uv run pytest -q` → all pass (was 238 before; expect ~300).
- [x] `uv run ruff check .` → `All checks passed!`; `uv run ruff format --check .` (one file reported "would
  reformat": find it and format it only if it is a new file).

### Step 10 — Docs (CLAUDE.md requirements) ✅
- [x] BUSINESS.md: decisions D1–D7 under "Platform model" and a "Traveller delivery" rules section (owner-approved).
- [x] DECISIONS.md: H-034 RBAC (two roles, DB role `console_auth`, server-side sessions), H-035 excerpts
  (write-time copy + purge), H-036 delivery (outbox, courier in the gateway, deep link, code check), H-037
  spoken-email redaction; each with date and model.
- [x] CONSTRAINTS.md: #2 note (console identity under `console_auth`; tenant users pinned by membership); a new rule
  that trip data goes only to verified contacts and transcripts only of calls after confirmation; #10: Telegram Bot
  API and Gmail SMTP approved by the owner (2026-12-26).
- [x] ARCHITECTURE.md, FLOW.md (login path; contact tools → outbox → courier; excerpt path), CHECKLIST.md (new test
  counts and CLI commands), ROLLBACK.md (below), `features/FEATURE-rbac-traveller-delivery.md`.
- [x] `.env.example`: remove `ADMIN_PASSWORD`; add `SMTP_*`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`,
  `DELIVERY_ALLOWLIST`, `CONSOLE_SECURE_COOKIES`, `DELIVERY` (placeholders only).
- [x] README: console sign-in section.

### Step 11 — Owner steps (local switch-over)
1. Create a bot with @BotFather; put `TELEGRAM_BOT_TOKEN` and `TELEGRAM_BOT_USERNAME` in `.env`.
2. **Rotate the Gmail app password**: it was pasted into the chat on 2026-12-26. Update `SMTP_PASS` afterwards.
3. Stop gateway :8010 and console :8765, then run `uv run travel-core migrate` (expect `applied:
   005_access_delivery.sql`).
4. `uv run travel-core console-user add --email <you> --role platform_admin --tenant platform` (hidden password
   prompt). Optional tenant login: `--role tenant_user --tenant lumen`.
5. Remove `ADMIN_PASSWORD` from `.env` (no longer read). Restart both; the gateway log should show
   `traveller delivery on: email=True telegram=True`.

### Step 12 — Live end-to-end (record in `docs/E2E-RUN-<date>-DELIVERY.md`)
- [ ] Browser or phone call: verify a trip → give your email + Telegram number → spelled back → yes → code email
  arrives (no trip data in it) → read code → trip summary email + Telegram link email.
- [ ] Open the link → bot replies "Connected" → trip summary on Telegram; a second open of the link fails.
- [ ] Hang up → transcript arrives by email and Telegram; the email address is `[redacted]` in it.
- [ ] Console: platform admin turns Lumen excerpts on → a hotel call shows an excerpt in Lumen's view (tenant login)
  → turn off → the excerpt is gone.
- [ ] Tenant login tries `#/p/overview` and `/admin/api/tenant/skyline/*` → refused.

### Step 13 — Commit
One commit per area (schema+access, console RBAC, delivery, UI, tests, docs), no AI trailers (CONSTRAINTS #13).

---

## Rollback
- Not committed yet: `git restore` the modified files listed by `git status` and delete the new files
  (`access.py`, `auth.py`, `delivery/`, `005_access_delivery.sql`, the spec and this plan).
- After migrating a database: 005 only adds things (plus a widened CHECK). To undo, drop the new tables
  (`traveller_messages`, `traveller_contacts`, `partner_settings`, `console_audit`, `console_sessions`,
  `console_users`), the columns `partner_calls.excerpt` and `platform_reads.actor`, the function
  `console_user_tenant_check`, the role `console_auth`, and the `005_access_delivery.sql` row in
  `schema_migrations`. Then restore the CHECK on `pending_confirmations.action` (with no `contact` rows left).
- Rehearse on a copy first (e.g. `tv_rehearsal`), as for 004.

## Accepted risks and limits
- **Excerpt race:** a call that hangs up while the switch goes off may write an excerpt after the purge. The tenant
  API hides it while the switch is off.
- **At-least-once delivery:** if the courier dies between sending and marking sent, a message can go twice.
- **Spoken-email redaction is a heuristic.** Turns near contact tools are also kept out of excerpts.
- **Telegram link:** whoever opens the link from the confirmed inbox links their Telegram. Forwarding that email is
  the traveller's choice.
- **Hackathon scale:** the login limiter is in memory (one console process). Gmail SMTP sending limits apply.
- **Later:** role split (support / finance), email opt-out by voice, outbox retention job, traveller self-serve
  portal.
