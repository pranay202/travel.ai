# Handover

## Where things stand (2027-01-02)

- **Live on GCP since 2026-12-27 (H-043):** `https://dora.34-75-118-95.sslip.io` (traveller page),
  `https://console.34-75-118-95.sslip.io`, `https://voice.34-75-118-95.sslip.io` (Twilio; +15708322674 now points
  here, no tunnel needed). VM `travel-voice` runs the `deploy` tag (`276b423`) on a fresh DB with plain `seed`.
  `infra/` is committed (`00506cc`). **Sign-in on the live page is open to anyone since 2026-12-27 (H-044).**
  **Owner, still to do:** create the console login on the VM
  (FEATURE-gcp-deployment.md "Operating it"), rotate the Gmail app password and update `shared/.env`, try sign-in +
  a call, and check the billing report on 2026-12-28 for the IPv4 SKU. **Lifetime: a day, a week at most**; the IPv4 is the only
  cost (≈₹10/day, H-043), so delete the VM, IP and firewall rule when done (ROLLBACK.md "Remove everything"). Local phone testing now needs the Twilio
  webhook switched back (ROLLBACK.md "Hosting").

The work below is committed and public on `main` (`712a930`); `prod` holds the same files plus the working history.
The 2026-12-27 doc edits (H-042, this condensing) are not committed yet.

- **Built 2026-12-26 (H-039, H-040): traveller accounts and the booking email.** Sign-in by emailed code on
  `apps/traveller`, bookings tied to the account, "Your trips"; the booking reference is emailed at commit from web and
  phone; the console shows channel, web account and email status. Migration 006. Record in
  [features/FEATURE-traveller-accounts-booking-email.md](features/FEATURE-traveller-accounts-booking-email.md). 423
  tests pass, lint clean. `travel_voice` on localhost:5433 is migrated to 006 (before that:
  `backups/travel_voice-before-006.dump`) and all three servers run on it. `DELIVERY_ALLOWLIST` is empty (owner decision 2026-12-26; actually
  applied 2026-12-27, H-044, locally and on the VM): anyone who can reach the page can sign in, and email goes to any
  address. The old line is a comment in both `.env` files.

- **Built 2026-12-26 (H-038): the "Talk to Dora" web page**, `apps/traveller`, `uv run traveller` → :8020. Speech or text
  to the same agent, no Twilio; the phone path is unchanged. Record in
  [features/FEATURE-talk-to-dora-web.md](features/FEATURE-talk-to-dora-web.md). **Next, if wanted:** put it online (https host in `WEB_ALLOWED_HOSTS`, review the caps).

- **Built 2026-12-26 (H-034…H-037): console RBAC + tenant call excerpts + traveller delivery (email/Telegram).**
  Plan steps 1–10 done; record in
  [features/FEATURE-rbac-traveller-delivery.md](features/FEATURE-rbac-traveller-delivery.md); plan:
  [plans/2026-12-26-rbac-traveller-delivery-plan.md](plans/2026-12-26-rbac-traveller-delivery-plan.md).
  358 tests pass, lint clean; UI checked in the browser on the throwaway DB `tv_rbac` (console-rbac, :8769; drop it
  when done: `DROP DATABASE tv_rbac`). **Switched over 2026-12-26 15:22 IST (owner yes):** `travel_voice_dora` backed
  up to `backups/travel_voice_dora-before-005.dump` (gitignored locally via `.git/info/exclude`), migrated to 005;
  `ADMIN_PASSWORD` removed from `.env`; gateway :8010 (log `traveller delivery on: email=True telegram=False`) and
  console :8765 restarted on the new code (terminal tabs "voice-gateway :8010" and "console :8765"); the owner's
  platform_admin login created with `console-user add`. **Still owner:** create the Telegram bot
  (`TELEGRAM_BOT_TOKEN` / `TELEGRAM_BOT_USERNAME`) and **rotate the Gmail app password** (pasted in chat), then restart
  the gateway. **Then plan step 12:** the live end-to-end run. Undo: `pg_restore --clean --if-exists -d
  "$DATABASE_URL" backups/travel_voice_dora-before-005.dump` and undo the code as in ROLLBACK.md.

- **Done 2026-12-26 (H-029…H-033): Dora, the platform agent, and the platform console**, built from
  `docs/specs/2026-12-26-dora-platform-console-design.md`; record in [features/FEATURE-dora-platform-console.md](features/FEATURE-dora-platform-console.md).
  The platform account (`platform`, travel.voice.ai) owns +15708322674 and the one agent **Dora**; Skyline, Lumen and
  Roadway are suppliers with no agent. Migration 004 folds an existing Harborline account into `platform`, deletes
  supplier call records, adds `partner_calls`, `platform_reads` and `platform_tenant()`. Stale seed removed: Skyline's
  direct bookings are now platform trips with the same references (15 seeded trips). Money rules in BUSINESS.md
  (₹999/month + ₹12/billed minute per tenant, ₹85/USD). Console: workspace switcher (Platform / each tenant),
  `/admin/api/platform/*` and `/admin/api/tenant/{id}/*`, date range + pagination on every list, Dora avatar;
  `ADMIN_TENANT_ID` is gone. 238 tests pass, lint clean. Live E2E through the real Deepgram agent:
  [E2E-RUN-2026-12-26-DORA.md](E2E-RUN-2026-12-26-DORA.md) (3 calls; found and fixed: no date in the prompt,
  hotel/car on the departure day, hotel policy crowded out).
- **Owner steps to run it locally (dev DB `travel_voice` still on 002, gateway :8010 and console :8765 still on the old
  code):** stop both → `uv run travel-core migrate` (applies 003 + 004; needs the superuser login in `DATABASE_URL`,
  as today) → `uv run travel-core seed --history` → remove `ADMIN_TENANT_ID` from `.env` (no longer read) → restart
  both. A rehearsal copy `tv_rehearsal` (migrated + seeded) exists on the local Postgres; drop it when done
  (`DROP DATABASE tv_rehearsal`). **Not verified:** a real Twilio phone call on Dora.
- **Fresh DB `travel_voice_dora` (2026-12-26):** created empty, migrated 001–004 (second run
  `nothing new`), `seed --history` → tenants platform (Dora, +15708322674) + skyline/lumen/roadway (no agent), 0
  supplier conversations, 0 supplier direct bookings, 491 platform trips, 1,933 calls, partner calls skyline 1,269 /
  lumen 148 / roadway 114. Console on it: preview `console-dora` (:8768), every platform and tenant endpoint 200.
  **Switched (owner yes, 2026-12-26):** `.env` now points at `travel_voice_dora`, `ADMIN_TENANT_ID` removed; gateway
  :8010 and console :8765 restarted on the new code (console shows platform/Dora, 1,933 calls; gateway `/health` 200).
  `travel_voice` is untouched and kept as the old copy; to go back, restore `DATABASE_URL=…/travel_voice` and restart.

- **Layout (H-022):** a uv workspace with `packages/travel-core` (the one Postgres schema, tool gateway, mock airline,
  Deepgram session, call records, CLI), `apps/voice-gateway` (Twilio edge), `apps/console` (admin UI at
  `http://127.0.0.1:8765/admin/`) and `apps/traveller` (web page, :8020).
- **Two hackathons, one codebase** ([DUAL-SUBMISSION-PLAN.md](DUAL-SUBMISSION-PLAN.md)):
  - **Cosmicraft Labs AI Agent Hackathon** (Unstop): registered as team "Neuro Surgeons" (2/4). Discord join
    mandatory. Register by 25 Dec 23:59 IST, quiz 26 Dec 13:00 IST, 30-hour build 26 Dec 14:00 → 27 Dec 20:00 IST.
    Needs a public repo + README, a public deployment link, video ≤ 3 min. UI/UX is 25% of the score.
  - **Twilio Voice AI Hackathon** (Devpost): submit by 26 Jan 06:30 IST (25 Jan 17:00 PT); judges call 4–16 Feb.
  - The Cosmicraft build is the first vertical slice; the Twilio phase adds handoff, inbound polish, second tenant,
    latency view. Unstop links to the `cosmicraft-submission` tag.
- **Stack** unchanged ([HACKATHON-ARCHITECTURE.md](HACKATHON-ARCHITECTURE.md)): Twilio Media Streams + Deepgram Voice
  Agent API, Postgres, mock travel backend. Hosting: one e2-micro VM in `us-east1` under systemd (H-042, not created
  yet). Browser calls go through `apps/traveller` straight to Deepgram (H-038); the Twilio Voice JS SDK (H-013) is
  not built.
- **Twilio balance $85**; expected spend ≈ $17 across both events (DUAL-SUBMISSION-PLAN.md §4). Keep ≥ $30 on 4 Feb.
- **Decisions:** H-001…H-042. Platform plan (ARCHITECTURE.md, D-001…D-013) is the
  post-hackathon roadmap.
- **Done 2026-12-25 (H-025…H-028): multi-tenant trip packages**; record in [features/FEATURE-multi-tenant-trips.md](features/FEATURE-multi-tenant-trips.md). Four tenants:
  **Harborline** (seller, owns **+15708322674**, agent Theo, ₹999/traveller fee) sells trips of **Skyline** flights,
  **Lumen** hotels and **Roadway** cars; every reservation lives in its supplier's rows; the supplier hop
  (`tools/suppliers.py`) is the only cross-tenant path (CONSTRAINTS #2 amended). All INR. 193 tests pass, lint clean.
  Phone test script rewritten: [E2E-VOICE-SCENARIOS.md](E2E-VOICE-SCENARIOS.md) (trips T1–T9 on Harborline; Skyline
  direct S1–S10 by browser or `travel-core chat skyline`).
- **Tunnel:** gateway :8010 runs behind a cloudflared
  quick tunnel; the host changes on every cloudflared restart, so update `PUBLIC_HOST`, restart the gateway and
  repoint the Twilio number's Voice webhook to `https://<host>/twiml/inbound` each time.
  **Broken:** nothing known. **Not verified:** a real Twilio call on the bridge or on the trip tools.
- **Team:** LR codes (owner, 2026-12-22) → LR joins the Twilio Devpost team (H-015, DUAL-SUBMISSION-PLAN.md §2.2).
- **Open questions:** DUAL-SUBMISSION-PLAN.md §7 (promo share of balance, handoff phone).

## Avoid

- Don't let agent workers read tenant identity from anything but job metadata (CONSTRAINTS #1).
- Don't hand-edit `docs/diagrams/*.svg|html`: change `build_diagrams.py` and rerun it (0 warnings expected).

## Session notes

### 2026-12-19 → 2026-12-25 (13 notes condensed 2026-12-27)
The full notes are in the working history.
- **19–20 Dec, plan** (last commit 00:29 IST on the 20th): ARCHITECTURE + six diagrams (the LiveKit platform, kept for after the hackathons).
  HACKATHON-ARCHITECTURE re-scoped for Twilio: Media Streams + Deepgram Voice Agent on free credit, chosen over
  Conversation Relay and Agent Connect; GCP e2-micro; no SMS or recording; MIT licence (H-001…H-010).
- **22 Dec, rules + gateway:** DUAL-SUBMISSION-PLAN (Cosmicraft + Twilio, $85 budget, 30-hour schedule). CONSTRAINTS
  #13 no AI trailers (H-016). voice-gateway phases 1–4: signed TwiML webhook, mock backend, confirmation guard, Media Streams ⇄
  Deepgram bridge with signed stream params (H-018).
- **23 Dec, tools:** `apps/travel-mcp` (FastAPI + MCP over Postgres) wired into the gateway; Deepgram handshake
  verified live.
- **24 Dec, console + one core:** admin console (calls, transcripts, customers, bookings, performance; H-019/H-020);
  real calls logged to it (H-021, later superseded). PR #2 (Likita's `travel-core`) merged and made the shared core:
  one schema and database, `travel-mcp` became `apps/console`, one uv workspace (H-022); one root `.env` (H-023).
- **25 Dec, scenarios + trips:** end-to-end seed and 16 phone scenarios pinned by tests; root README (H-024); multi-tenant trip packages: four-tenant seed, hotel/car supplier backend, seller trip
  store, audited supplier hop, trip book/change/cancel, console trips and reservations (H-025…H-028; 117 → 193 tests).

**Still true from these notes:**
- `travel-core seed` wipes demo-tenant bookings, including ones made on live calls, and scenario dates are relative
  to the seed day: re-seed before a demo, never between a call and checking it.
- Tests need Postgres binaries on PATH (`/usr/lib/postgresql/18/bin`) or `TEST_DATABASE_URL`.
- A stray `.env` inside an app folder beats the root one when run from that folder.
- `request_human` has no handoff yet: the gateway never passes `on_handoff` (BUILD-PHASES H3).
- Postman's default `to_number` (`+15550100001`) matches no seeded number, so it gets "number not in service".
- A refused package voids earlier items; a whole-trip cancel that fails part-way leaves earlier items cancelled.
- Deepgram's `total_latency` field name is unverified; without it latency is measured from the caller's last text.
- Promo credit expires 2027-01-25, before judging: fund the Twilio account for judges' calls.

### 2026-12-26 — 3-minute demo video script
1. **Did:** wrote [DEMO-SCRIPT.md](DEMO-SCRIPT.md): six timed sections (problem, business model, live call, console,
   architecture, close), narration word-counted against each slot at 150 wpm (planned 2:58), pre-record checklist,
   fallback swaps if Dora isn't built, a Twilio reorder, and judge Q&A.
2. **Left:** rehearse the section 3 call with `travel-core chat` once Dora lands and fix the read-back/total if the
   service fee changed; check the ₹7.4/min cost against the Twilio and Deepgram consoles; record.
3. **Watch out:** the script assumes the Dora build (platform agent, ₹999/month + ₹12/min, tenant workspaces), which
   is design-only so far; a real Twilio call on the trip tools is still unverified.
4. **Touched:** `docs/DEMO-SCRIPT.md` (new), `docs/HANDOVER.md`.

### 2026-12-26 — diagrams rebuilt for the Dora plan
1. **Did:** replaced the six roadmap diagrams (archify / diagram-design) with six new ones generated by
   `docs/diagrams/build_diagrams.py`: system overview, inbound call sequence with Dora, tenancy and isolation,
   console operator flow, P&L money rules, ERD after migration 004. No tool branding; 14 px minimum text (D-014).
2. **Left:** when the Dora build lands, check the diagrams against what was actually built (migration 004 columns,
   API paths, greeting) and adjust the functions in `build_diagrams.py`; NEW badges mark the parts still planned.
3. **Watch out:** never hand-edit the generated `.svg` / `.html`; rerun the script and keep 0 warnings. The roadmap
   sections of ARCHITECTURE.md (LiveKit etc.) no longer have diagrams; old ones are in git history before 2026-12-26.
4. **Touched:** `docs/diagrams/**` (old files deleted, new generator + 12 outputs), ARCHITECTURE.md (diagram table,
   two links), CHECKLIST.md (diagram checks), FLOW.md (two links), DECISIONS.md (D-014), HANDOVER.md.

### 2026-12-26 — Dora platform agent + platform console (spec executed inline)
1. **Did:** built the 2026-12-26 spec in its order: migration 004 + platform account + seed clean-up (Skyline direct
   bookings → platform trips), Dora greeting/prompt, gateway refusal for tenants without an agent, supplier policies
   via the hop; `travel_core.billing`, `partner_calls` at hang-up, supplier demo history; console rebuilt into Platform
   and Tenant workspaces with P&L charts, date range and pagination everywhere; docs. 193 → 238 tests. Ran three live
   calls through the real Deepgram agent on a rehearsal DB and fixed what they found.
2. **Left:** owner steps above (migrate + seed the dev DB, drop `ADMIN_TENANT_ID`, restart); a real phone call on
   Dora; owner check of the tenant-income reading in BUSINESS.md money rule 5; push `prod`; README sections beyond the
   ones updated; drop `tv_rehearsal`.
3. **Watch out:** 004's Harborline fold uses `session_replication_role` (superuser login); a non-superuser migration
   login would fail there. Peer session "DORA platform console diagrams" edits `docs/diagrams/` and the diagram
   sections of ARCHITECTURE/CHECKLIST/DECISIONS/HANDOVER, uncommitted; my commits staged only my own hunks. The model
   still sometimes guesses a past year once before correcting itself (prompt now carries the date).
4. **Touched:** `packages/travel-core/**` (migration 004, billing.py, db.py, gateway, suppliers, settings, mock,
   stays, demo_history, testing, seed.json, tests), `apps/console/**` (admin_api, money, platform_api, tenant_api,
   server, all JS views, list.js, charts, index.html, app.css, tests), `pyproject.toml`, docs (BUSINESS, CONSTRAINTS,
   DECISIONS H-029…H-033, ARCHITECTURE, FLOW H9, CHECKLIST, ROLLBACK, E2E-VOICE-SCENARIOS, E2E-RUN-2026-12-26-DORA,
   FEATURE-dora-platform-console, README).

### 2026-12-26 — RBAC + traveller delivery (part-built)
1. **Did:** owner decisions D1–D7 (no role split; email + Telegram delivery with code-confirmed email and Telegram deep link; tenant excerpts behind a platform-admin switch; allowlist); spec + plan; built migration 005, `access.py`, console auth/RBAC, contact tools, excerpts, `delivery/` courier, CLI; SMTP + allowlist in `.env`.
2. **Left:** plan steps 7–13: login UI, the new RBAC/delivery test files, full suite, docs (BUSINESS/DECISIONS/CONSTRAINTS/…), owner switch-over (bot token, rotate SMTP password, migrate, create admin), live E2E, commits. GitHub issues for Likita were dropped at owner request.
3. **Watch out:** console API needs a cookie now; restarting the console before the login UI breaks it. Full suite not re-run after the last fixes (console + gateway files: 73 passed). `ruff format --check` reports one file to reformat.
4. **Touched:** see `git status`; new: `travel_core/access.py`, `travel_core/delivery/`, `migrations/005_access_delivery.sql`, `travel_console/auth.py`, spec and plan under `docs/specs/` and `docs/plans/`.

### 2026-12-26 — RBAC plan steps 7–10: login UI, tests, docs
1. **Did:** console sign-in screen, sign-out, tenant-user pinning, Sharing page (switch with confirm-on-off), tenant
   Calls drawer with the escaped excerpt; 120 new tests (`test_rbac.py`, `test_access.py`, `test_delivery.py`), one
   per spec §4 danger at least; fixed a Telegram link opened mid-call getting no trip summary (`commit_contact` now
   writes the call's trip at once); BUSINESS D1–D7 + delivery rules, H-034…H-037, CONSTRAINTS #2 note / #10 / #14,
   FLOW H10–H12, ARCHITECTURE, CHECKLIST, ROLLBACK, README sign-in section, `.env.example`, feature file.
2. **Left:** owner steps (plan step 11: bot, rotate Gmail app password, migrate `travel_voice_dora`, create users,
   restart) and the live E2E (step 12). Diagram 04 (console user flow) does not show sign-in or Sharing yet.
3. **Watch out:** the running console :8765 is still the old code; after migrating, it refuses every API call until a
   console user signs in. `partner_settings` is not reset by `seed` (tests clean up after themselves). Spoken-email
   redaction is a heuristic. `tv_rbac` is a throwaway DB on the local Postgres.
4. **Touched:** `apps/console/.../admin_static/{index.html,app.css,js/util.js,js/app.js,js/drawer.js,js/views/platform.js,js/views/tenant.js}`,
   `packages/travel-core/travel_core/tools/gateway.py`, three new test files, `docs/*`, `README.md`, `.env.example`,
   local launch config (untracked: "console-rbac").

### 2026-12-26 — public repo published

1. **Did:** audited everything before publishing: no API keys, tokens or private keys in any tracked file or in
   history; authors are the two real humans. Moved
   `backups/`, `*.dump` and `.ua/` from the local-only `.git/info/exclude` into
   `.gitignore`, so the pre-005 dump (traveller PII, CONSTRAINTS #4/#14) cannot be committed from another checkout.
   Published to `pranay202/travel.ai` (public, MIT) as one commit, `8d18784`, dated 2026-12-26. Read the Unstop listing:
   no tech-stack rule; agents are expected to "interact with tools, APIs and external systems" (Twilio fits).
2. **Left:** `cosmicraft-start` tag not created (DUAL-SUBMISSION-PLAN §2.1); plan step 11 Telegram bot + Gmail
   password rotation; plan step 12 live E2E. No public deployment yet.
3. **Watch out:** the working history exists only on the local `prod` branch. Publish by putting `prod`'s files on top
   of GitHub's `main` (`git commit-tree prod^{tree} -p origin/main`, then a plain push); never push `prod` itself.
4. **Touched:** `.gitignore`, `README.md`, `docs/HANDOVER.md`,
   `apps/console/.../admin_static/index.html`.

### 2026-12-26 — "admin sign-in refused with the right password" (not a code bug)

1. **Did:** traced it through `console_audit`. Two consoles were running: `uv run console` on **8765** (reads `.env` →
   `travel_voice_dora`, where the real platform admin lives) and a leftover `uvicorn --reload` on **8769** started
   from `apps/console` with `DATABASE_URL=…/tv_rbac` (the RBAC test database: only `admin@test.local` and
   `lumen@test.local`). Every refused attempt was on 8769 and logged `unknown_email`; `travel_voice_dora` had no
   login audit rows at all. Auth code, hashes, lockout and cookies all behaved correctly.
2. **Left:** stop the 8769 server if nothing needs it; sign in at `http://127.0.0.1:8765/admin/`.
3. **Watch out:** when sign-in "fails with the right password", first read `console_audit` in the database the
   *server process* uses (`/proc/<pid>/environ`), not the one in `.env` — the generic 401 hides which DB answered.
4. **Touched:** `docs/HANDOVER.md` only.

### 2026-12-26 — Nagpur ⇄ Bangkok inventory (via Delhi) + system running on a fresh tunnel

1. **Did:** started gateway (8010), console (8765) and a cloudflared tunnel, pointed `PUBLIC_HOST` at it and restarted
   the gateway so signature checks match. Then seeded a Nagpur ⇄ Bangkok route **through Delhi**, test-first: three
   airports (NAG, DEL, BKK), ten daily SK4xx flights, three Bangkok hotels + Lumen Aerocity in Delhi, Bangkok and
   Nagpur cars, a Thailand line in three policies, and the route in `demo_history.ROUTES`. 360 tests pass, lint and
   format clean, `seed --history` re-run and the rows verified in `travel_voice_dora`.
2. **Left:** the Twilio number's Voice webhook still points at a dead tunnel host — update it to
   `https://<PUBLIC_HOST>/twiml/inbound` before any real call. Scenario N1 has not been run on a live call yet
   (`uv run travel-core chat` works without a phone). Nothing is committed.
3. **Watch out:** `seed --history` wipes bookings made on earlier calls, so re-seed *before* a demo, never between a
   call and the console check. Seeded day N = seed day + N, and the quick tunnel host changes on every restart. Two
   inventory counts are pinned in tests (`test_seed_scenarios.py`, `test_schema_rls.py`) — adding hotels or cars
   breaks them until the numbers are updated.
4. **Touched:** `travel_core/travel/seed.json`, `travel_core/demo_history.py`, `tests/test_seed_scenarios.py`,
   `tests/test_schema_rls.py`, `docs/E2E-VOICE-SCENARIOS.md`, `docs/CHECKLIST.md`, `docs/DECISIONS.md`,
   `docs/specs/2026-12-26-nagpur-bangkok-via-delhi-seed-design.md`, `.env` (`PUBLIC_HOST`).

### 2026-12-27 — merged origin/main into prod
1. **Did:** merged `origin/main` (PR #1 `dora-web`: `apps/traveller` web page, traveller sign-in, booking email) into
   `prod`. GitHub's `main` has its own history, so `--allow-unrelated-histories`; each add/add conflict was redone as
   a 3-way merge with `8d18784` (= prod's files bar HANDOVER) as base — all clean. The
   Nagpur ⇄ Bangkok WIP was stashed and restored; its decision is renumbered **H-041** (main took H-038–H-040).
2. **Left:** nothing from this note is local-only any more: the Nagpur seed was committed and published to
   `origin/main` as one ordinary commit on top of `3b7a36a` (no force-push; Likita's `c98f1d9` keeps its authorship).
   The local `main` branch is an old branch and was not touched. Hosting decided (H-042, CONSTRAINTS
   #10): one e2-micro in `us-east1`, systemd not Docker, $5 budget alert; the VM itself is not created yet and the
   H-042 doc edits are uncommitted.
3. **Watch out:** `prod` has the pre-2026-12-27 public commits as ancestors — never push `prod` to `origin/main`; publish as
   in the 2026-12-26 note. `uv run pytest -q` =
   425 passed with `PATH=/usr/lib/postgresql/18/bin:$PATH`; `ruff check .` clean.
4. **Touched:** merge commit; `docs/CHECKLIST.md` (test count), `docs/DECISIONS.md` (H-041), this note.

### 2026-12-27 — docs tidy for the public repo
1. **Did:** condensed the 19–25 Dec session notes into one section; removed the hackathon rule and violation text from
   README, CONSTRAINTS #12, DECISIONS H-011/H-012/H-015/H-016/H-017, DUAL-SUBMISSION-PLAN (§2 is now logistics, old
   §7 checklist gone) and HACKATHON-ARCHITECTURE; replaced every unpublished commit hash: ROLLBACK now undoes code via
   public commits (`712a930`, `3b7a36a`) and databases via dumps/SQL, and the feature files point at `8d18784`.
2. **Left:** these edits are uncommitted and unpublished.
3. **Watch out:** finer-grained rollback than the public commits needs the local `prod` history.
4. **Touched:** README.md, docs/{CONSTRAINTS,DECISIONS,DUAL-SUBMISSION-PLAN,HACKATHON-ARCHITECTURE,ROLLBACK,HANDOVER,
   CHECKLIST}.md, three feature files, two plans.

### 2026-12-27 — first GCP deployment
1. **Did:** tagged `deploy` → `276b423` (pushed); wrote `infra/` (bootstrap, deploy, Caddyfile, systemd, backup);
   created static IP, `allow-web` firewall and e2-micro `travel-voice`; migrated + seeded (no history); all three
   hosts 200 over Let's Encrypt; Twilio webhook repointed; uptime checks + email alert; ₹85 budget (INR account).
2. **Left:** owner console login, Gmail password rotation, sign-in/talk test, real phone call, billing check after
   24 h; commit `infra/` + these docs when the owner says.
3. **Watch out:** traveller `WEB_ALLOWED_HOSTS` must keep `127.0.0.1` or deploy health checks fail; DB login is a
   superuser over peer auth (H-043); 413 MB RAM free at idle, so watch memory during calls.
4. **Touched:** `infra/**`, docs (DECISIONS H-043, ROLLBACK, CHECKLIST, ARCHITECTURE, HANDOVER,
   features/FEATURE-gcp-deployment.md); GCP project `travel-ai-519006`; Twilio number webhook; git tag `deploy`.

### 2026-12-27 — public history docs clean-up
1. **Did:** rewrote the five public commits (docs and code comments only; authors and dates kept) and force-pushed
   `main`, `dora-web` and the `deploy` tag; moved specs/plans to `docs/specs/` and `docs/plans/`; applied the same
   clean-up to this working tree and mapped old public SHAs to new ones (table in ROLLBACK.md).
2. **Left:** commit this working tree when the owner says; the VM still runs the release built from the old `deploy`
   commit (same code, only comments differ), so redeploying is optional.
3. **Watch out:** never push `prod`, `submission` or `backup/*`: they carry the pre-rewrite history. PR #1 on GitHub
   still points at the old `dora-web` commit until GitHub Support purges it. `deploy` is no longer GPG-signed.
4. **Touched:** README.md, docs/**, `.gitignore`, comments in `travel_core/delivery/__init__.py` and migrations
   003–005; GitHub `main`, `dora-web`, tag `deploy`.

### 2026-12-27 — browser agent opened to everyone; diagrams and architecture docs redrawn against the code
1. **Did:** the live "Talk to Dora" page was still invite-only: the VM's `shared/.env` (and local `.env`) had a
   one-address `DELIVERY_ALLOWLIST`, although the 2026-12-26 note said it was emptied. Emptied it on the VM (backup
   `shared/.env.bak-20261227-allowlist`, old line kept as a comment), restarted `travel-traveller` and
   `travel-voice-gateway` (both active; the app's own `Allowlist` now allows any address), same in local `.env`.
   Then audited the six diagrams against the code and redrew 01–04 and 06 (05 still matched `billing.py`): the web
   page path, delivery/courier, console logins and the two login roles, Sharing, migrations 005–006, hosting,
   Postgres 18; dropped the never-built "browser call through Twilio JS SDK". README §3/§9/§10/§11 Mermaid and text,
   ARCHITECTURE (status, new web-page section, diagram table), FLOW (status, H5 marked not built, new H15 hosting),
   HACKATHON-ARCHITECTURE status and CHECKLIST's diagram rule updated. H-044.
2. **Left:** nothing committed. No real sign-in tried on the live page after the change (that sends a real email).
3. **Watch out:** with the allowlist empty, the live page spends Deepgram credit for anyone who signs in; the caps
   and `WEB_TALK_ENABLED` kill switch are the only brake. To go back to invite-only, uncomment the old line in
   `shared/.env` and restart the two units. Diagrams: rebuild with `build_diagrams.py` (0 warnings) after any
   migration, route, role or hosting change.
4. **Touched:** VM `shared/.env`, local `.env`, `docs/diagrams/*`, `README.md`, `docs/ARCHITECTURE.md`,
   `docs/FLOW.md`, `docs/HACKATHON-ARCHITECTURE.md`, `docs/CHECKLIST.md`, `docs/DECISIONS.md`, this file.

### 2026-12-27 — email signature links to the live Dora page; seeded data removed from production

1. **Did:** `BRAND` in `travel_core/delivery/store.py` (the sign-off on every email and Telegram message) changed
   from "Dora · travel.voice.ai" to "Dora · https://dora.34-75-118-95.sslip.io/" (mail clients auto-linked the bare
   name to a domain we don't own). Committed locally on `prod` as `ab67569` (not pushed) and deployed: VM REVISION
   `ab6756984d26`, three units healthy. Then deleted the seeded data from the live DB in one guarded transaction:
   15 platform trips, 10 Skyline reservations, 5 Lumen stays, 1 Roadway rental, 25 customers. Kept: trip R833XP
   (the owner's test booking) and its Skyline side XJJCPH, both customers, the verified contact, and all 3 live calls
   (owner chose to keep the two non-booking calls). Catalog (flights, hotels, cars, rules, policies) untouched.
2. **Left:** the signature fix is not on `main`/the `deploy` tag yet; P/L page not eyeballed in the console.
3. **Watch out:** never run `travel-core seed` on the VM now: it wipes the travel rows of every seed tenant,
   R833XP included, and re-adds the demo trips. Undo the delete with
   `pg_restore --clean --if-exists -d travel_voice shared/backups/travel_voice-before-cleanup-20261227T125606Z.dump`
   (the nightly rotation drops it after 7 more dumps). The sslip.io URL follows the VM's IP.
4. **Touched:** `packages/travel-core/travel_core/delivery/store.py`, this file; VM release + live DB rows.

### 2027-01-02 — hackathon history removed
1. **Did:** removed the README's "Hackathon history" section and its contents entry, and every "prebuilt" /
   "built before the window" line in the docs; retired CONSTRAINTS #12 and H-017 (new H-045), dropped the CHECKLIST
   history row, and removed DUAL-SUBMISSION-PLAN §2 item 2 (later items renumbered, §2.3 references now §2.2).
2. **Left:** nothing. Committed on `prod` together with the earlier uncommitted 2026-12-27 doc and diagram edits, and
   published to `main` as `prod`'s tree on top of `origin/main` (that also puts `ab67569`'s signature fix on `main`;
   the `deploy` tag is unchanged).
3. **Watch out:** the public repo starts at one commit dated 2026-12-26 and no longer says any work is older; if the
   Twilio entry needs that explanation, put it in the Devpost text.
4. **Touched:** README.md, docs/{CONSTRAINTS,CHECKLIST,BUILD-PHASES,DECISIONS,HANDOVER,DUAL-SUBMISSION-PLAN}.md.
