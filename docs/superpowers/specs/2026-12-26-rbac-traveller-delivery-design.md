# Console RBAC, tenant call excerpts and traveller delivery (email + Telegram)

Date: 2026-12-26 · Author: Claude Opus 5.5 (`claude-opus-5-5`) · Status: owner-approved decisions, built on `prod`.

## Owner decisions (2026-12-26)

1. **No role split for hackathon scope.** Two console roles only: `platform_admin` and `tenant_user`.
2. **Travellers get their booking info, call transcripts and trip info over email and Telegram**, within their own
   scope. Dora asks for an email and a Telegram phone number on the call and confirms them.
3. **Tenants may see a redacted excerpt of the calls that touched their services**, but only when the platform admin
   turns it on for that tenant. Off by default.
4. **Telegram linking:** by a one-time deep link sent in an email to a confirmed address (not a share-contact flow).
5. **Email confirmation:** Dora spells the address back and gets a yes; the first email to a new address carries only
   a 6-character code and no trip data; the address is confirmed when the caller reads the code back to Dora (same or
   later call).
6. **Transcripts:** only calls that end after the contact was confirmed. Trip info itself may go at once (the caller
   already heard it on the call after verification).
7. **Send safety:** `DELIVERY_ALLOWLIST` in `.env` (owner's address only while testing); any other address is
   recorded as `suppressed` and never sent.

## 1. Console RBAC

### Principals
| Role | Tenant pinned to | Can open |
|---|---|---|
| `platform_admin` | the platform account | everything: Platform workspace, every supplier's Tenant workspace (audited), sharing settings |
| `tenant_user` | one supplier (from its membership row, never the URL) | its own Tenant workspace only |

A trigger keeps role and tenant consistent: a platform admin's tenant is the `platform`-kind account, a tenant user's
is a `supplier`-kind account.

### Login and sessions
- `console_users` (email, scrypt password hash, role, tenant, active, failed-login counter, lock).
- `POST /admin/api/auth/login` → opaque random session token in an `HttpOnly`, `SameSite=Strict`, `Path=/admin`
  cookie (`Secure` when served over https or `CONSOLE_SECURE_COOKIES=1`). Only the SHA-256 of the token is stored
  (`console_sessions`). 12 h absolute lifetime, 2 h idle. Logout revokes it. Disabling a user kills their sessions on
  the next request (every request re-reads the user row).
- 5 failed logins lock the account for 15 min; unknown emails cost the same scrypt work (no user enumeration by
  timing); the same generic 401 for every failure.
- State-changing requests need the `X-Console: 1` header (CSRF: a cross-site form cannot set it) on top of
  `SameSite=Strict`.
- No anonymous mode: `ADMIN_PASSWORD` is gone. Users are created with `travel-core console-user add`.
- Auth tables belong to a separate database role, `console_auth`. The application role `travel_app` (used by the
  voice gateway and all tenant queries) has no grant on them, so a bug in tenant code cannot read password hashes.

### Enforcement (two walls)
1. **App wall:** `/admin/api/platform/*` needs `platform_admin` (403 otherwise). `/admin/api/tenant/{id}/*`: a
   platform admin may name any of the platform's suppliers; a tenant user may name only their own tenant: any other
   id answers **404** (no probing which tenants exist). `/workspace` returns only the tenant's own entry for a tenant
   user; `/status` is platform-only.
2. **Database wall:** unchanged RLS on `app.tenant_id`; every query is one tenant's transaction.

### Audit
- `platform_reads` gains `actor` (console user id): every platform-admin read of a supplier says who read it. A tenant
  user reading their own data is not a platform read and writes no row there.
- `console_audit` records logins (ok / failed / locked), logouts and sharing changes.

## 2. Tenant call excerpts (platform-admin switch)

- `partner_settings` (platform-owned rows, one per supplier): `share_excerpts boolean default false`.
- `GET /admin/api/platform/sharing`, `PUT /admin/api/platform/sharing/{supplier}` (platform admin, `X-Console`).
- At hang-up, when the switch is on for a touched supplier, `partner_calls.excerpt` gets a copy written in the
  supplier's own transaction (like the rest of the row): at most 12 turns, each ≤ 300 chars, taken only from the
  caller turn just before and the agent turn just after **each tool call that hopped to that supplier**. Text is
  already redacted (emails, 8+ digit runs: phone and card numbers); Dora's traveller-contact tool turns are skipped.
- Turning the switch off **purges** existing excerpts from that supplier's rows (and the tenant API hides the field
  whenever the switch is off: defense in depth). Turning it on applies to new calls only.
- Residual risk, accepted: an excerpt window can mention another part of the same trip (e.g. the flight time in a
  hotel's excerpt). Windows are kept tight to limit it.

## 3. Traveller contacts and delivery

### On the call (tool gateway)
- `save_contact(email?, telegram_phone?)` — needs a verified trip/booking or a booking just made on this call (the
  customer is known). Normalises (email lower-case, strict pattern, no CR/LF; phone must be E.164 with a country
  code), returns the address spelled out and a `confirmation_id`. Dora reads it back; `commit_contact` needs the
  caller's clear yes (the same consent guard as book/change/cancel).
- Commit stores `traveller_contacts` rows as `pending` and queues a **code email** (6 chars from the reference
  alphabet, SHA-256 stored, 24 h expiry, 5 tries). Telegram rows wait for the email to be confirmed.
- `confirm_contact_code(code)` — the caller reads the code; success marks the email `verified`, queues the trip
  summary and, if a Telegram number is pending, a **Telegram link email** (one-time `t.me/<bot>?start=<token>`,
  SHA-256 stored, 24 h, single use).
- A new contact for a customer who already has a verified one triggers a notice to the existing verified contacts.
- Tool arguments `email`, `telegram_phone`, `code` never reach the audit trail; transcripts already redact emails and
  long digit runs.

### Scope rules (what a traveller receives)
- Only for their own customer record: every message row names one customer and one contact of that customer, checked
  again at send time (contact still verified, not revoked, same customer).
- Trip summary: the verified trip of the call (items, dates, confirmations, status, total) — no supplier P&L, no
  other traveller's contact details.
- Transcripts: only calls of that customer that ended after the contact's `verified_at`, redacted as stored.

### Outbox and courier
- `traveller_messages` (outbox): one row per message, `dedupe_key` unique, so a retried close or a double click never
  sends twice. Status `queued → sent | failed | suppressed`; up to 5 attempts with backoff.
- The courier runs inside the voice-gateway process when `SMTP_HOST` is set (async task; SMTP runs in a worker
  thread so the audio loop never waits, CONSTRAINTS #5). Telegram updates are long-polled (no public webhook) when
  `TELEGRAM_BOT_TOKEN` is set. `travel-core courier` runs the same loop standalone.
- Telegram `/start <token>`: valid unused token → the Telegram contact becomes `verified` with that chat id, the
  token is burned, the trip summary goes to the chat. Invalid/used/expired → one generic reply, nothing else.
  `/stop` revokes that chat's contacts.
- Email bodies are plain text plus HTML with every value escaped. Headers are built by `email.message` (no raw
  header strings), and addresses with CR/LF are rejected before they are stored.

## 4. Dangers this design must keep closed (each has a test)
1. Tenant user reads another tenant by editing the URL → 404.
2. Tenant user reads platform pages or a platform call by id → 403.
3. Session forged, expired, idle too long, revoked, or user disabled → 401.
4. Brute force → lock after 5 failures; unknown emails take the same time and answer.
5. Settings changed by a tenant user, or without the CSRF header → 403.
6. `travel_app` (gateway, tenant code) reads `console_users` / `console_sessions` → permission denied.
7. Excerpts appear while the switch is off, survive a switch-off, carry an email/phone, or come from another
   supplier's part of the call → never.
8. A supplier ever sees a traveller's email or Telegram number → never.
9. Contact saved without verification or without a clear yes → refused.
10. Code guessing → 5 tries then locked; expired codes refused; codes are per contact.
11. Trip data or transcripts sent to an unconfirmed address, to a revoked contact, or another customer's data → never.
12. Transcript of a call before the contact was confirmed → never.
13. Telegram link replayed, expired, or guessed → refused; one chat cannot pull another customer's data.
14. Email header injection through a spoken address → rejected at normalisation.
15. Non-allowlisted address while the allowlist is set → suppressed, never sent.
16. Outbox retries / double close → one message.
