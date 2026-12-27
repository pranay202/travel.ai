# Handover

## Where things stand (2026-12-26)

- **Built 2026-12-26 (H-039, H-040): traveller accounts and the booking email.** Sign-in by emailed code on
  `apps/traveller`, bookings tied to the account, "Your trips"; the booking reference is emailed at commit from web and
  phone; the console shows channel, web account and email status. Migration 006. Record in
  [features/FEATURE-traveller-accounts-booking-email.md](features/FEATURE-traveller-accounts-booking-email.md). 423
  tests pass, lint clean. Not committed yet. `travel_voice` on localhost:5433 is migrated to 006 (before that:
  `backups/travel_voice-before-006.dump`) and all three servers run on it. `DELIVERY_ALLOWLIST` was emptied on
  2026-12-26 (owner decision): anyone who can reach the page can sign in, and email goes to any address. The old line is
  a comment in `.env`.

- **Built 2026-12-26 (H-038): the "Talk to Dora" web page**, `apps/traveller`, `uv run traveller` → :8020. Speech or text
  to the same agent, no Twilio; the phone path is unchanged. Record in
  [features/FEATURE-talk-to-dora-web.md](features/FEATURE-talk-to-dora-web.md). Not committed
  yet. **Next, if wanted:** put it online (https host in `WEB_ALLOWED_HOSTS`, review the caps).

- **Built 2026-12-26 (H-034…H-037): console RBAC + tenant call excerpts + traveller delivery (email/Telegram).**
  Plan steps 1–10 done and committed on `prod` (not pushed); record in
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
  "$DATABASE_URL" backups/travel_voice_dora-before-005.dump` and check out `c2d561b`'s parent code.

- **Done 2026-12-26 (H-029…H-033): Dora, the platform agent, and the platform console**, built from
  `docs/specs/2026-12-26-dora-platform-console-design.md` on branch `prod` (4 commits after `2465278`,
  not pushed); record in [features/FEATURE-dora-platform-console.md](features/FEATURE-dora-platform-console.md).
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

- **Phase: prebuild (H-017).** Layout since H-022 (2026-12-24): a uv workspace with `packages/travel-core` (the one
  Postgres schema, tool gateway, mock airline, Deepgram session, call records, CLI), `apps/voice-gateway` (Twilio edge)
  and `apps/console` (admin UI at `http://127.0.0.1:8765/admin/`, formerly travel-mcp). PR #2 (Likita's travel-core)
  is merged (commit `1d2043e`) and the restructure is committed right after it on `hack/cosmicraft` (not pushed). Prebuild is allowed openly with real commit
  dates and README disclosure (CONSTRAINTS #12).
- **Two hackathons, one codebase** ([DUAL-SUBMISSION-PLAN.md](DUAL-SUBMISSION-PLAN.md)):
  - **Cosmicraft Labs AI Agent Hackathon** (Unstop): registered as team "Neuro Surgeons" (2/4). Discord join
    mandatory. Register by 25 Dec 23:59 IST, quiz 26 Dec 13:00 IST, 30-hour build 26 Dec 14:00 → 27 Dec 20:00 IST.
    Needs a public repo + README, a public deployment link, video ≤ 3 min. UI/UX is 25% of the score.
  - **Twilio Voice AI Hackathon** (Devpost): submit by 26 Jan 06:30 IST (25 Jan 17:00 PT); judges call 4–16 Feb.
  - The Cosmicraft build is the first vertical slice; the Twilio phase adds handoff, inbound polish, second tenant,
    latency view. Unstop links to the `cosmicraft-submission` tag; deployment frozen on it until Cosmicraft results.
- **Stack** unchanged ([HACKATHON-ARCHITECTURE.md](HACKATHON-ARCHITECTURE.md)): Twilio Media Streams + Deepgram Voice
  Agent API, one FastAPI service + Postgres on a GCP e2-micro VM, mock travel backend. **Added:** browser calls
  through the Twilio Voice JS SDK (H-013, owner approved 2026-12-22).
- **Twilio balance $85**; expected spend ≈ $17 across both events (DUAL-SUBMISSION-PLAN.md §4). Keep ≥ $30 on 4 Feb.
- **Decisions:** H-001…H-016 (H-011…H-016 new). Platform plan (ARCHITECTURE.md, D-001…D-013) is the
  post-hackathon roadmap.
- **Done 2026-12-25 (H-025…H-028): multi-tenant trip packages**, 14 commits `5ba06a4..` on branch **`prod`** (not
  pushed; `hack/cosmicraft` was moved back to `5ba06a4` = origin by owner choice); record in [features/FEATURE-multi-tenant-trips.md](features/FEATURE-multi-tenant-trips.md). Four tenants:
  **Harborline** (seller, owns **+15708322674**, agent Theo, ₹999/traveller fee) sells trips of **Skyline** flights,
  **Lumen** hotels and **Roadway** cars; every reservation lives in its supplier's rows; the supplier hop
  (`tools/suppliers.py`) is the only cross-tenant path (CONSTRAINTS #2 amended). All INR. 193 tests pass, lint clean.
  Phone test script rewritten: [E2E-VOICE-SCENARIOS.md](E2E-VOICE-SCENARIOS.md) (trips T1–T9 on Harborline; Skyline
  direct S1–S10 by browser or `travel-core chat skyline`).
- **Tunnel:** gateway :8010 runs behind a cloudflared
  quick tunnel; the host changes on every cloudflared restart, so update `PUBLIC_HOST`, restart the gateway and
  repoint the Twilio number's Voice webhook to `https://<host>/twiml/inbound` each time.
  **Broken:** nothing known. **Not verified:** a real Twilio call on the bridge or on the trip tools.
  Root `README.md` (H-024) and `.ua/` are still uncommitted, and the README still describes the pre-trip Skyline
  setup (Skyline owning the number): update it before committing.
- **Owner actions before 26 Dec:** DUAL-SUBMISSION-PLAN.md §7 (Discord, Twilio number + geo permissions + usage
  triggers, check promo share of the $85, Deepgram key, GCP VM).
- **Team:** LR codes (owner, 2026-12-22) → LR joins the Twilio Devpost team (H-015, DUAL-SUBMISSION-PLAN.md §2.5).
- **Open questions:** DUAL-SUBMISSION-PLAN.md §8 (promo share of balance, handoff phone).

## Avoid

- Don't let agent workers read tenant identity from anything but job metadata (CONSTRAINTS #1).
- Don't hand-edit `docs/diagrams/*.svg|html`: change `build_diagrams.py` and rerun it (0 warnings expected).

## Session notes

### 2026-12-19 — architecture planning
1. **Did:** studied livekit/agents v1.9.6 (FallbackAdapter, Deepgram/AssemblyAI plugins, SessionReport, simulation
   types, testing API), installed archify 3.4.0 globally (`archify`, doctor passes), wrote docs/ plan
   and six diagrams; all diagram checks pass (diagram-design self_check + verify_geometry; archify finalize, all four gates).
2. **Left:** owner review of Proposed decisions and open questions; then repo scaffolding (apps/, packages/, infra/)
   and a first vertical slice: one tenant, one SIP number, Triage agent, conversation capture.
3. **Watch out:** `lk agent simulate` is assumed LiveKit Cloud-only (not verified), which is why we build our own
   simulator; check before investing heavily. Detailed component diagram (03) has long auto-routed edges. Readable,
   but a grid layout could tidy it.
4. **Touched:** `docs/` (ARCHITECTURE, DECISIONS, CONSTRAINTS, BUSINESS, FLOW, CHECKLIST, HANDOVER),
   `docs/diagrams/**`; outside repo: `archify`, `archify-pr`.

### 2026-12-19 — hackathon re-scope
1. **Did:** read the Twilio Voice AI Hackathon page and Official Rules (Devpost blocks automated fetches; read via
   Chrome), wrote HACKATHON-ARCHITECTURE.md (rules → design, criteria → features, two Mermaid diagrams checked to
   render with mermaid 10.9.1, components, data model, hosting/abuse limits, 5-week plan), H-001…H-006 in DECISIONS,
   H1–H4 in FLOW, banner on ARCHITECTURE.md.
2. **Left:** owner answers to HACKATHON-ARCHITECTURE §9; then week-1 skeleton (number → Conversation Relay → streamed LLM reply, deployed).
3. **Watch out:** Conversation Relay TwiML attribute names and message fields in the doc are from memory: check them
   against current Twilio docs before coding. Whether Conversation Relay offers Deepgram TTS is unverified.
   Agent Connect was not evaluated. Promo credit expires 2027-01-25, before judging, so fund the account for judging calls.
4. **Touched:** `docs/HACKATHON-ARCHITECTURE.md` (new), `docs/DECISIONS.md`, `docs/FLOW.md`, `docs/HANDOVER.md`, `docs/ARCHITECTURE.md` (banner).

### 2026-12-19 — hackathon cost choices
1. **Did:** priced every allowed voice stack and hosting option; picked Media Streams + Deepgram Voice Agent (free
   credit) over Conversation Relay (+$0.07/min) and Agent Connect (≈$0.10/min); GCP e2-micro Always Free hosting;
   cut SMS/recording; rewrote HACKATHON-ARCHITECTURE.md (new §2 cost tables, diagrams re-checked with mermaid 10.9.1),
   H-007…H-010, FLOW H1–H4, CONSTRAINTS #1 note + #10 approved hackathon vendors, MIT LICENSE.
2. **Left:** owner answers to §10; week-1 accounts + VM + bridge skeleton (start from Deepgram/Twilio reference app).
3. **Watch out:** prices are from 2026-12-19 searches, partly secondary sources (Media Streams $0.004/min is a 2019
   figure); Deepgram message names are from memory; free-tier terms (Deepgram credit, GCP egress 1 GB) can change;
   free LLM tiers were rejected for rate limits.
4. **Touched:** `docs/HACKATHON-ARCHITECTURE.md`, `docs/DECISIONS.md`, `docs/CONSTRAINTS.md`, `docs/FLOW.md`, `docs/HANDOVER.md`, `LICENSE` (new).

### 2026-12-22 — dual-hackathon re-plan
1. **Did:** read the Cosmicraft Unstop listing (theme, timeline, scoring, submission) and re-checked Twilio's Official
   Rules (ownership, prior work, testing access, multiple entries) via Chrome; wrote DUAL-SUBMISSION-PLAN.md
   (rules side by side, compliance rules, browser-call credit saver, $85 budget, 30-hour schedule, Twilio phase);
   H-011…H-014; CONSTRAINTS #12; FLOW H5; CHECKLIST submission checks; banners in HACKATHON-ARCHITECTURE.md.
2. **Left:** owner answers to §8 (Q1 answered: LR codes, joins Devpost team, H-015;
   Q2 answered: Voice JS SDK approved, H-013); owner prep in §7 before
   26 Dec 13:00 IST; then the 30-hour build.
3. **Watch out:** prices are search results (Twilio India mobile $0.0496/min, Client $0.004/min; Media Streams price
   not found): check the console. Cosmicraft has no written rule on prior work; the no-code-before-window rule is our
   own caution. If any of the $85 is promo credit, it expires 25 Jan.
4. **Touched:** `docs/DUAL-SUBMISSION-PLAN.md` (new), `docs/DECISIONS.md`, `docs/CONSTRAINTS.md`, `docs/FLOW.md`,
   `docs/CHECKLIST.md`, `docs/HACKATHON-ARCHITECTURE.md`, `docs/HANDOVER.md`, `docs/ROLLBACK.md` (new). Opened
   PR pranay202/travel.voice.ai#1.
### 2026-12-22 — prebuild starts
1. **Did:** owner reframed CONSTRAINTS #12 (H-017): prebuild allowed if done openly with real commit dates and README
   disclosure; refused staging/backdated replay into a second repo. Added BUILD-PHASES.md. Built phases 1-3 in
   `apps/voice-gateway`: config, mock backend + seed, tools + confirmation guard, signature-checked TwiML webhook.
   12 pytest tests pass (`cd apps/voice-gateway && uv run pytest -q`).
2. **Left:** phases 4-11 in BUILD-PHASES.md. Next is the Media Streams <-> Deepgram bridge.
3. **Watch out:** Media Streams / Deepgram message names are from memory; verify against current docs before phase 4.
   Tool state is in memory (no Postgres until phase 7). Seed phone number is fake (+15550100000). Ask Cosmicraft
   organisers on Discord whether prior code is allowed. No AI trailers in commits (CONSTRAINTS #13).
4. **Touched:** `apps/voice-gateway/**` (new), `docs/BUILD-PHASES.md` (new), `docs/CONSTRAINTS.md`, `docs/DECISIONS.md`,
   `docs/HANDOVER.md`, `.gitignore`.


### 2026-12-22 — phase 4 bridge
1. **Did:** wrote `bridge.py` (Twilio Media Streams <-> Deepgram Voice Agent, barge-in `clear`, tools off the audio
   loop, KeepAlive, hard call cap), `/media` in `main.py`, minimal `agent_config.py`, and `stream_auth.py` (signed stream
   params, H-018). Message names verified against current docs. 23 pytest tests pass (`uv run pytest -q`), incl. replay
   tests for handshake, audio both ways, barge-in, tool call, guard state across calls, forged-token refusal.
2. **Left:** one real call through a `cloudflared` tunnel (needs Twilio number webhook, `TWILIO_AUTH_TOKEN`,
   `DEEPGRAM_API_KEY`, `PUBLIC_HOST` in `.env`). Then phase 5 (prompt, function schemas from the registry).
3. **Watch out:** Deepgram auth header `Token <key>` is unconfirmed; Settings model names (`nova-3`, `gpt-4o-mini`,
   `aura-2-thalia-en`) are unverified until a real call. Concurrency cap and silence hangup are phase 10, not done.
   Chunk size for Deepgram->Twilio audio is passed through as received.
4. **Touched:** `apps/voice-gateway/src/voice_gateway/{bridge,agent_config,stream_auth,main,twiml}.py`,
   `tests/test_bridge.py`, `pyproject.toml` (pytest asyncio_mode), `docs/{BUILD-PHASES,DECISIONS,FLOW,HANDOVER}.md`.

## 2026-12-23 session note
1. Did: built `apps/travel-mcp` (FastAPI + MCP, 6 tools, schema+seed auto-applied at startup); 3 tests pass; HTTP smoke test OK.
2. Left: wire into voice-gateway tools; tenant_id/RLS; limited DB role; commit (nothing committed yet).
3. Watch out: `mcp<2` pin; `.env` DATABASE_URL is superuser; tests mutate seeded data (PRDB34 moves flights).
4. Touched: `apps/travel-mcp/**`, `docs/DECISIONS.md`, `docs/HANDOVER.md`.

## 2026-12-23 (session 2)
1. Did: wired voice-gateway to travel-mcp (`TRAVEL_MCP_URL`, `tools/mcp_client.py`, 5 new tests, 28 pass). Deepgram handshake verified live with the MCP function schemas. Added bridge lifecycle logging, `logging.basicConfig`, and caught `WebSocketDisconnect` on close. Restarted the gateway on :8010.
2. Left: root cause of the earlier live Twilio call failure is NOT confirmed. Two calls showed "connection open" with no bridge output, because logging was off. Place a test call and read the new logs. Nothing committed; travel-mcp must be running on :8765.
3. Watch out: `.env` needs `TRAVEL_MCP_URL=http://127.0.0.1:8765/mcp/` (trailing slash, or 307/404). Tunnel URL changes on cloudflared restart and must match `PUBLIC_HOST`.
4. Touched: `apps/voice-gateway/src/voice_gateway/{main,bridge,config,agent_config}.py`, `tools/{mcp_client,travel_tools}.py`, `tests/test_mcp_tools.py`, `pyproject.toml`, `.env.example`.

## 2026-12-24 session note
1. Did: admin console in travel-mcp: `003_calls.sql` (calls/turns/tool_calls, tenant_id + RLS), `demo_seed.py` (60 days,
   ~2k calls, removable), read-only `admin_api.py` at `/admin/api`, vanilla-JS UI at `/admin/` (overview, calls + transcript
   drawer, customers, bookings, flights, Aria performance, write actions, system health; light/dark; CSV export). 14 + 28 tests pass.
2. Left: restart the :8765 travel-mcp to pick up the console (dev copy ran on :8766); owner OK on Google Fonts (H-019);
   gateway writing `calls` (phase 7); visual check at phone width (only DOM-measured); commit.
3. Watch out: demo flights/bookings are real rows the agent can see and book (`demo_seed --clear` removes them); dates
   are relative to the seed day, so `--reset` before a demo; set `ADMIN_PASSWORD` before exposing the port.
4. Touched: `apps/travel-mcp/src/travel_mcp/{server,admin_api,demo_seed}.py`, `sql/003_calls.sql`, `admin_static/**`,
   `tests/test_admin_api.py`, local launch config, docs (DECISIONS H-019/H-020, FLOW H7, CHECKLIST, ROLLBACK, BUILD-PHASES, features/).

## 2026-12-24 session note 2
1. Did: real calls now reach the console: gateway `call_log.py` (recorder + background HTTP sink, redaction, outcome
   derivation), bridge/twiml/config/main wiring, travel-mcp `ingest_api.py` (`/internal/calls/{id}/start|end`,
   idempotent, `INGEST_TOKEN` or loopback). Stale "live" rows expire after 15 min. Tests: gateway 36, travel-mcp 17.
2. Left: restart :8765 and :8010; place one real Twilio call and check it on `/admin/`; align tenant ids
   (`tenant_skybridge` vs `tenant_pride`, H-021); commit.
3. Watch out: `AgentStartedSpeaking.total_latency` field name is from memory; if absent the fallback measures from the
   caller's ConversationText (later than end of speech, so it reads low-ish). Set `INGEST_TOKEN` on both sides once
   the services are on different hosts.
4. Touched: `apps/voice-gateway/src/voice_gateway/{call_log,bridge,twiml,config,main}.py`, `tests/test_call_log.py`,
   `.env.example`; `apps/travel-mcp/src/travel_mcp/{ingest_api,server,admin_api}.py`, `tests/test_ingest.py`,
   `.env.example`; docs (DECISIONS H-021, FLOW H6/H7, BUILD-PHASES 7, CHECKLIST, HANDOVER, features/).

### 2026-12-24 — PR #2 merged; one core, one database (H-022)
1. **Did:** merged PR #2 (`travel-core`) as a merge commit; made it the shared core (`packages/travel-core`) with one
   schema (`002_unified.sql`: customers, generated-reference bookings, full-name verification, call records, tenant
   numbers); rewired voice-gateway onto it (Twilio-only bridge, DB tenant lookup, enforced concurrency cap); turned
   travel-mcp into `apps/console` on the same DB (no MCP, no ingest, tenant-driven UI); one uv workspace; removed the
   duplicated mock/guard/recorder/settings code; 110 tests, lint clean, browser smoke on a throwaway DB.
2. **Left:** push when ready (committed without AI trailers, CONSTRAINTS #13); confirm the two proposed business items; move
   `.env` files to the new DB; one real Twilio call; wire `on_handoff` for `request_human` (BUILD-PHASES H3).
3. **Watch out:** `travel-core seed` wipes all travel data for the demo tenants (bookings made on live calls too);
   tests need Postgres binaries on PATH (`/usr/lib/postgresql/18/bin`); H-021 is superseded (the gateway now holds
   DB credentials); the pre-merge working tree is saved as `refs/backup/pre-pr2-merge` (ROLLBACK.md).
4. **Touched:** root `pyproject.toml`/`uv.lock`/`conftest.py`/`.gitignore`, `packages/travel-core/**`,
   `apps/voice-gateway/**`, `apps/console/**` (moved from `apps/travel-mcp`), local launch config, docs (DECISIONS,
   BUSINESS, FLOW, CHECKLIST, ROLLBACK, BUILD-PHASES, HANDOVER, features/FEATURE-unified-core.md,
   features/FEATURE-admin-console.md).

### 2026-12-24 — one root `.env` (H-023)
1. **Did:** added `travel_core/env.py` and wired it into the CLI, gateway and console; one root `.env.example`; merged
   the two local app `.env` files into the root `.env` (key names checked, values never printed; `TRAVEL_MCP_URL`
   dropped, `TWILIO_ACCOUNT_SID` kept for later); created local DB `travel_voice`, migrated, seeded with history.
2. **Left:** delete `apps/*/.env.merged-into-root` once the root `.env` is confirmed; restart the running services.
3. **Watch out:** a stray `.env` inside an app folder would win over the root one when running from that folder.
4. **Touched:** `packages/travel-core/travel_core/env.py`, `cli.py`, `pyproject.toml`; voice-gateway `config.py`;
   console `server.py`, `pyproject.toml`; root `.env.example`, `.gitignore`; READMEs; docs (DECISIONS, CHECKLIST,
   HANDOVER, ROLLBACK).

### 2026-12-25 — end-to-end seed + voice test script
1. **Did:** extended `seed.json` (Skyline: 7 bookings, 18 flights, 5 policies, one per call path) and taught the seed
   loader optional flight/booking `status`; wrote `docs/E2E-VOICE-SCENARIOS.md` (16 phone scenarios) and
   `tests/test_seed_scenarios.py` pinning their amounts; 117 tests pass; re-seeded DB; started cloudflared tunnel,
   gateway :8010 and console :8765 (logs in the session scratchpad).
2. **Left:** repoint the Twilio number's Voice webhook to the new tunnel host and run the scenarios on a real call;
   commit (nothing committed this session); `request_human` still has no `on_handoff` (S14 expects the apology).
3. **Watch out:** scenario dates are relative to the seed day, so re-seed on test day and between write scenarios;
   any new seed booking changes the count asserted in `test_demo_history_is_removable_and_spares_the_seed`
   (now derived from seed.json) and new DEL→BLR / BOM→DXB flights would change pinned rebooking options.
4. **Touched:** `packages/travel-core/travel_core/travel/{seed.json,mock.py}`, `tests/test_booking.py`,
   `tests/test_seed_scenarios.py` (new); root `.env` (`PUBLIC_HOST`); docs (E2E-VOICE-SCENARIOS new,
   features/FEATURE-e2e-seed new, CHECKLIST, HANDOVER).

### 2026-12-25 — root README (plain-language pipeline guide) + knowledge graph
1. **Did:** wrote the root `README.md` for non-specialists: the cast of components, one call end to end, how the
   Deepgram Voice Agent listens/thinks/speaks, which models and why (Flux, Claude Haiku 5.5 → GPT-5.4-mini, Aura-2;
   H-003/H-007), the tools, the safety rails, tenancy, the call record, console pages, repo map, run steps, built vs
   not built, glossary and the "Hackathon history" section (CONSTRAINTS #12); 9 Mermaid diagrams, all render-checked
   with Mermaid 11. Built an Understand-Anything knowledge graph in `.ua/` (322 nodes, 950 edges, 10 layers, 14-step
   tour, code lessons for the 41 tour files) and used it to cross-check the README. Decision H-024.
2. **Left:** decide whether `.ua/` is committed (only `knowledge-graph.json`, `meta.json`, `fingerprints.json`,
   `config.json`, `.understandignore`, `code-lessons.json` are worth keeping; `intermediate/`, `tmp/` and
   `.trash-*` are scratch) or added to `.gitignore`; fill the README's "Built inside the window" during Cosmicraft;
   nothing committed this session.
3. **Watch out:** the Postman collection's default `to_number` (`+15550100001`) matches no seeded number (Harborline is
   `+15550100000`), so that request gets "number not in service"; README facts are from the working tree on
   2026-12-25 — update its status table when outbound calls, hand-off or the browser page land.
4. **Touched:** `README.md` (new), `docs/DECISIONS.md` (H-024), `docs/HANDOVER.md`, `.ua/**` (generated, untracked);
   outside the repo: the understand-anything plugin's `node_modules` + core build (pnpm 12.30.1 via corepack).

### 2026-12-25 — multi-tenant trip packages (plan executed inline)
1. **Did:** executed `docs/plans/2026-12-25-multi-tenant-trip-packages.md` tasks 1–10 with TDD: migration
   003, four-tenant seed, hotel/car supplier backend, seller trip store, supplier hop with audit, trip booking /
   change / cancel tools, Harborline demo history, voice script, console trips + Reservations page, docs. 117 → 193
   tests. Committed the previous session's e2e-seed WIP first (`0857ebc`).
2. **Left:** owner steps above (migrate + re-seed dev DB, `ADMIN_TENANT_ID=harborline`, restart); a real phone run of
   E2E-VOICE-SCENARIOS T1 (the 7-item read-back is long: check it fits the ~3-minute demo); README update; push `prod`.
3. **Watch out:** refused packages void earlier items and retire the quote (re-prepare); timeouts void nothing (the
   retry resumes). A whole-trip cancel that fails mid-way leaves earlier items cancelled. Suite takes ~65 s (demo
   history generation is ~7 s per test that runs it).
4. **Touched:** `packages/travel-core/**` (migration 003, `travel/{mock,stays,trips,backend,seed.json}`,
   `tools/{gateway,suppliers,trip_tools,definitions}`, `voice/settings.py`, `demo_history.py`, `cli.py`, tests),
   `apps/console/**` (admin_api, drawer, business view, nav), `apps/voice-gateway/tests`, docs (CONSTRAINTS, BUSINESS,
   DECISIONS H-025…H-028, ROLLBACK, ARCHITECTURE, FLOW H8, CHECKLIST, E2E-VOICE-SCENARIOS, FEATURE file).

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

### 2026-12-26 — squashed submission history, disclosure kept

1. **Did:** audited everything before publishing — no API keys, tokens or private keys in any tracked file or any of
   the 460 history blobs; authors are the two real humans.
   Moved `backups/`, `*.dump` and `.ua/` from the local-only `.git/info/exclude` into
   `.gitignore`, so the pre-005 dump (traveller PII, CONSTRAINTS #4/#14) cannot be committed from another checkout.
   Owner chose to **squash
   the published history to one commit dated 2026-12-26**, re-dating nothing.
   Rewrote README "Hackathon history" to stand on its own now that `git log` no longer carries the dates: it states
   the repo starts at one commit, that the work predates it,
   the before/inside-window split, and that the entry does not
   meet either rule if those rules are real. **Published to `pranay202/travel.ai`** (public, MIT detected,
   `main` = `6d50a1c`: one commit, one branch, no PRs) from the local orphan branch `submission`; `origin` already
   pointed there. `travel.voice.ai` was tried first and abandoned for this purpose — deleting its branches would not
   have hidden the old history, because its PRs #1–#3 keep those commits, dates and authors readable and GitHub does
   not let anyone delete a pull request. It stays **private** as the working repo. Also read the Unstop listing
   directly: no tech-stack rule, agents are expected to "interact with tools, APIs and external systems" (Twilio is
   fine), no AI-usage or prior-code rule, no disqualification terms, FAQ tab empty.
2. **Left:** real history is **local only** — `prod`, plus `refs/remote-snapshot/2026-12-26/*` pinning all seven of
   `travel.voice.ai`'s original heads and `archive/*` for its two remote-only branches. Open PR #3 there
   ("consent, redaction, dates and latency", `9a61a4a`) is **not** an ancestor of `prod`: unmerged work, left alone.
   Confirm on Discord where the no-AI / no-prior-commit rules came from, since the listing has neither. The public
   deployment still serves the old code. `cosmicraft-start` tag not created (DUAL-SUBMISSION-PLAN §2.2); plan step 11
   Telegram bot + Gmail password rotation; plan step 12 live E2E.
3. **Watch out:** never force-push `submission` over `prod` — `prod` plus the snapshot refs are the only copy of the
   real authorship record, and DECISIONS/HANDOVER model attribution (CONSTRAINTS #13) is deliberately kept, not
   scrubbed. To republish after more work, build a fresh orphan commit rather than reusing `submission`:
   `git checkout --orphan pub prod && git commit && git push -f origin pub:main && git checkout prod`. The CHECKLIST
   row "No code before the Cosmicraft window" is stale — it encodes the pre-2026-12-22 rule and fails by design now.
4. **Touched:** `.gitignore`, `README.md` (Hackathon history), `docs/HANDOVER.md`,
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
   `prod` as `af0ad19`. main is the published orphan history, so `--allow-unrelated-histories`; each add/add conflict
   was redone as a 3-way merge with main's root `6d50a1c` (= prod's tree bar HANDOVER) as base — all clean. The
   Nagpur ⇄ Bangkok WIP was stashed and restored; its decision is renumbered **H-041** (main took H-038–H-040).
2. **Left:** nothing from this note is local-only any more: the Nagpur seed was committed and published to
   `origin/main` as one ordinary commit on top of `21fc408` (no force-push; Likita's `91c2f70` keeps its authorship).
   Local `main` (`557460c`) is the old pre-orphan branch and was not touched. CONSTRAINTS #10 hosting review
   (keep e2-micro with limits) awaits owner approval.
3. **Watch out:** `prod` now has `6d50a1c`/`91c2f70` as ancestors — never push `prod` to `origin/main`, it would
   publish the real history (republish via a fresh orphan commit, see the 2026-12-26 note). `uv run pytest -q` =
   425 passed with `PATH=/usr/lib/postgresql/18/bin:$PATH`; `ruff check .` clean.
4. **Touched:** merge commit; `docs/CHECKLIST.md` (test count), `docs/DECISIONS.md` (H-041), this note.
