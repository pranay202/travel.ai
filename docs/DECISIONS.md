# Decisions

Each entry: date · model that made or recorded it · decision · why · status.
"User" means the project owner decided; "Proposed" means awaiting confirmation.

### D-001 · 2026-12-19 · Build on livekit/agents (Python)
**Why:** requested by user. The framework gives the voice pipeline (VAD, turn detection, STT/LLM/TTS streaming,
interruptions), agent handoffs, function tools, SIP integration, worker dispatch, `SessionReport`, fallback adapters and a
text-mode testing API out of the box. Python (not the Node port) because the plugin ecosystem, testing API and examples are
Python-first. **Status:** User.

### D-002 · 2026-12-19 · Self-host LiveKit (server, SIP, egress) on Kubernetes
**Why:** user choice. Control over data location and cost. Accepted cost: we operate SFU/SIP/egress (UDP ranges, TURN,
scaling) and lose LiveKit Cloud-only features — notably the hosted `lk agent simulate` simulated user, so we build our own
simulator (D-010). **Status:** User.

### D-003 · 2026-12-19 · Channels v1: phone (PSTN via SIP) + web widget (WebRTC)
**Why:** user choice. Mobile SDK deferred; the web widget code path is the same LiveKit client model, so mobile adds little
backend work later. **Status:** User.

### D-004 · 2026-12-19 · Realtime STT = `stt.FallbackAdapter([Deepgram, AssemblyAI])`, order per tenant
**Why:** user wants both providers. The framework's FallbackAdapter switches provider on errors/timeouts without dropping the
call, so both are live in every session rather than "pick one". Default primary Deepgram nova-3 (low latency, keyterm
prompting, telephony-tuned); AssemblyAI Universal-Streaming as fallback or primary where a tenant/language does better.
Both receive the same travel keyterms. **Status:** Proposed.

### D-005 · 2026-12-19 · Post-call reference transcript via AssemblyAI async API
**Why:** gives a diarized, PII-redacted transcript for QA and analytics, and a reference to compute WER of the realtime
provider — the dashboard can then compare Deepgram vs AssemblyAI accuracy per tenant with real data. **Status:** Proposed.

### D-006 · 2026-12-19 · TTS = Deepgram Aura via `deepgram.TTS`
**Why:** keeps vendors to the two the user chose; Deepgram plugin ships TTS. Second TTS for fallback is an open question.
**Status:** Proposed.

### D-007 · 2026-12-19 · LLM is provider-agnostic behind `llm.FallbackAdapter`
**Why:** user did not specify. Proposed default: a fast model for turns (e.g. Claude Haiku 5.5) and a larger one for post-call
analysis and the simulator judge. The judge must be a different model than the agent under test to avoid self-grading.
**Status:** Proposed.

### D-008 · 2026-12-19 · Shared worker pool, tenant resolved per job from dispatch metadata
**Why:** one image serves all tenants, cheapest to run and simplest to deploy. Tenant identity comes only from metadata the
Platform API writes into SIP dispatch rules or web tokens, so a caller cannot claim another tenant. Enterprise tenants can
get a dedicated pool by `agent_name` without code changes. **Status:** Proposed.

### D-009 · 2026-12-19 · Postgres with Row-Level Security as the system of record
**Why:** relational data (tenants → agents → versions → conversations → turns) with strong isolation via RLS in one database;
pgvector covers knowledge-base retrieval without another store. ClickHouse only if analytics outgrows materialised views.
**Status:** Proposed.

### D-010 · 2026-12-19 · Own simulator with text / audio / phone modes, LiveKit-compatible scenario YAML
**Why:** self-hosting removes the hosted simulator (D-002). Text mode uses the framework's in-process testing API (fast, CI);
audio mode runs a simulated-caller agent in a real room to test STT, turn-taking and latency; phone mode tests the SIP path.
Scenario shape mirrors `scenarios.yaml` so suites remain portable. Verdict uses AND-semantics like `SimulationContext`.
**Status:** Proposed.

### D-011 · 2026-12-19 · Event bus = Redis Streams, SessionReport reconciles
**Why:** Redis is already required by LiveKit; streams + consumer groups are enough at v1 scale. Live events may be lost on a
worker crash, so the end-of-call `SessionReport` is the authoritative record and ingest is idempotent. Upgrade path NATS
JetStream. **Status:** Proposed.

### D-012 · 2026-12-19 · Tool gateway holds all tenant integration credentials (Vault)
**Why:** agent workers run untrusted LLM output; keeping secrets out of them limits blast radius, and one gateway gives
idempotency, rate limits, audit and mock routing for simulations. **Status:** Proposed.

### D-013 · 2026-12-19 · Diagrams: diagram-design for editorial overviews, archify for dense/auto-layout diagrams
**Why:** user asked for both. diagram-design caps at 9 nodes per diagram, so it draws the component overview and the call
sequence; archify's auto-layout handles the detailed component map, user flow, simulator sequence and the ~23-table ERD.
archify installed globally at user's request. **Status:** User. **Superseded by D-014
(2026-12-26).**

## Hackathon decisions (Twilio Voice AI Hackathon, see HACKATHON-ARCHITECTURE.md)

These apply to the hackathon build only. Platform decisions above stay as the post-hackathon roadmap unless noted.

### H-001 · 2026-12-19 · Voice stack = Twilio Conversation Relay, not LiveKit
**Why:** the rules require Conversation Relay or Agent Connect (recommended), or Media Streams / Elastic SIP, and the
Technological Implementation score asks how well those products are used. LiveKit behind Elastic SIP would qualify but
shows Twilio only as a SIP pipe, and self-hosting LiveKit is weeks of work that judges never see. Conversation Relay
gives STT, TTS, barge-in and DTMF over one text WebSocket, so build time goes into the agent. **Accepted cost:** less
control over STT/TTS (no FallbackAdapter, no AssemblyAI streaming), and the platform's LiveKit work is deferred.
Agent Connect not evaluated. **Supersedes for the hackathon:** D-001, D-002, D-003, D-004, D-006. **Status:** Superseded by H-007 (cost).

### H-002 · 2026-12-19 · Track 1 with a proactive outbound disruption-rebooking call as the headline
**Why:** Innovation asks to go beyond a standard support bot; an agent that calls the traveller first and completes
a rebooking is distinctive, matches the "workflow that starts with a phone call" example, and gives the video its
live call in the first 15 seconds. It also gives judges a hosted "call me" trigger, which the rules accept. Inbound
hotline and warm handoff round out the experience. **Status:** Proposed (also needs a BUSINESS.md approval, see
HACKATHON-ARCHITECTURE §9.6).

### H-003 · 2026-12-19 · LLM for turns: a small fast model with streaming tool use (proposal: Claude Haiku 5.5, `claude-haiku-5-5`)
**Why:** time-to-first-token dominates voice latency once Twilio handles STT/TTS; tool use is required for real work.
Consistent with platform open question #1. **Status:** Superseded by H-007 (LLM is Deepgram-managed, inside the free credit).

### H-004 · 2026-12-19 · One FastAPI service (`voice-gateway`) + Postgres; server-rendered console (Jinja/HTMX/SSE)
**Why:** one person must build it in five weeks and keep it running unattended through judging (to 2027-02-16). One
deployable and no frontend build keeps the surface small. Internal modules mirror the platform components (tool
layer ≈ Tool gateway, events ≈ Event bus) so they can split later. Next.js dashboard deferred. **Status:** Proposed.

### H-005 · 2026-12-19 · Mock travel backend, no real GDS
**Why:** real GDS/booking APIs add accounts, approvals and failure modes that do not affect the score; judges need
calls that work every time. The mock sits behind the same typed tool interface the platform's Tool gateway will
expose, so real connectors replace it without touching the agent. **Status:** Proposed.

### H-006 · 2026-12-19 · Keep tenant isolation rules in the hackathon cut
**Why:** two demo tenants (own number, persona, voice) show the platform idea cheaply. Tenant comes from the dialled
`To` number on a signature-validated Twilio webhook (CONSTRAINTS #1); tenant tables keep `tenant_id` + RLS
(CONSTRAINTS #2), so the schema grows into the platform instead of being thrown away. **Status:** Proposed. With one phone number, the second tenant is reached through outbound calls (H-009).

### H-007 · 2026-12-19 · Voice stack = Twilio Media Streams + Deepgram Voice Agent API
**Why:** owner rule "cheapest or free option the hackathon allows". Media Streams is an allowed product, and any AI
orchestrator is allowed. Deepgram's Voice Agent API bundles STT, a managed LLM and TTS at ≈$0.075/min, paid from the
$200 free signup credit, so the AI side costs $0. Twilio's share is voice minutes + ≈$0.004/min. Conversation Relay
would add ≈$0.07/min (≈$42 for 600 min) plus an LLM bill; Agent Connect ≈$0.10/min. Free Gemini/Groq tiers are
too rate-limited for live calls. Deepgram is already approved, and Deepgram and Twilio publish reference apps for
this exact bridge. **Accepted cost:** not the "recommended" product; the LLM runs inside Deepgram, so
whole-conversation tests need real calls; Media Streams list price is from 2019 and unconfirmed. **Fallback:**
Conversation Relay if the credit or terms change. **Status:** User-directed (cheapest allowed); option chosen in planning.

### H-008 · 2026-12-19 · Host on a Google Cloud e2-micro Always Free VM (Docker Compose, Caddy, sslip.io, Postgres on the VM)
**Why:** free hosts that sleep (Render, Koyeb free) fail Twilio's webhook timeout on a cold start; judges call at
random times through 2027-02-16. The e2-micro is always on and free in US regions, external IP included. Free egress
is about 1 GB/month against ≈0.85 GB of bridged audio for 600 min, so overage would cost cents. Oracle's Arm VM
(10 TB egress) is the alternative but often has no capacity. Caddy + Let's Encrypt on a `sslip.io` name gives free
TLS without buying a domain. `cloudflared` quick tunnel for local development. **Status:** User-directed (cheapest allowed).

### H-009 · 2026-12-19 · Cut SMS and call recording; one phone number
**Why:** cost. US SMS needs A2P 10DLC registration (fees and weeks of review); recording is $0.0025/min and the
agent's transcript events already give the text. A second number is $1.15/month and optional. **Status:**
User-directed (cheapest allowed).

### H-010 · 2026-12-19 · Licence = MIT
**Why:** the rules require an open-source licence shown on the repo page. MIT is the shortest, most permissive common
choice and costs nothing. Copyright line "travel.voice.ai contributors". **Status:** User-directed (cheapest allowed).

### H-011 · 2026-12-22 · Enter the same project in Cosmicraft Labs AI Agent Hackathon and Twilio Voice AI Hackathon
**Why:** Twilio's window (1 Dec–25 Jan) contains Cosmicraft's (26–27 Dec), so the Cosmicraft build becomes the
first vertical slice of the Twilio entry. **Status:** Accepted (owner asked for this approach).

### H-012 · 2026-12-22 · Tag the Cosmicraft submission
**Why:** linking Unstop to a tag keeps the submitted state fixed while Twilio work continues on `main`. Its timing
rule was replaced by H-017. **Status:** Accepted.

### H-013 · 2026-12-22 · Browser calling through the Twilio Voice JavaScript SDK as the default test and judge path
**Why:** a Client leg costs ≈ $0.004/min against ≈ $0.05/min for outbound calls to an Indian mobile, needs no
international dialling by Cosmicraft judges, and reuses the same TwiML → Media Streams → Deepgram path, so it still
counts as Twilio usage. **Rejected:** phone-only testing (≈ 6–12× the cost per minute). **Status:** Accepted (owner
approved the new dependency 2026-12-22, CONSTRAINTS #10).

### H-014 · 2026-12-22 · Twilio credit plan: ≈ $17 expected from $85, abuse guards over frugality
**Why:** estimated spend across both events is small (DUAL-SUBMISSION-PLAN.md §4); the real threat to the balance is
a public call button being abused. Guards: geo permissions (US, CA, IN), usage triggers $10/$25/$40, call length caps,
silence hang-up, 2 concurrent calls, per-IP/number caps, 10-minute SDK tokens, allowlisted outbound during Cosmicraft,
kill switch, keep ≥ $30 on 4 Feb. Prices are unconfirmed search results; check in the console. **Status:** Proposed.

### H-015 · 2026-12-22 · LR is a co-developer and joins the Twilio Devpost team
**Why:** owner confirmed LR (Cosmicraft teammate, "Neuro Surgeons") writes code, so LR is part of the team on both
events. LR registers on Devpost, is added to the project, prize split agreed in writing; LR commits under their own account.
**Status:** Accepted (owner).

### H-017 · 2026-12-22 · *(Retired 2027-01-02, see H-045; the number is kept so later references stay valid.)*

### H-018 · 2026-12-22 · Sign the Media Stream parameters; bridge refuses unsigned streams
`/media` is a public WebSocket, so a caller-side client could claim any `tenant_id`. The signature-checked webhook now
HMAC-signs (conversation_id, tenant_id, expiry) into a `token` TwiML parameter (`stream_auth.py`, keyed with the Twilio
auth token, 120 s TTL) and the bridge verifies it before opening Deepgram. **Why:** CONSTRAINTS #1. **Rejected:**
validating `X-Twilio-Signature` on the WS handshake, because the URL form Twilio signs for `wss` is unverified.
**Open:** Deepgram auth header is assumed `Authorization: Token <key>` (docs read 2026-12-22 don't show it); confirm on
the first real call.

### H-018 · 2026-12-23 · `apps/travel-mcp`: FastAPI MCP server over local Postgres `pride_travels`
Owner asked for Flask, then switched to FastAPI (matches voice-gateway; avoids a new framework, CONSTRAINTS #10).
Uses the official `mcp` SDK pinned `<2` (2.x renamed FastMCP), Streamable HTTP at `/mcp`, `psycopg` pool. Schema was
designed here (DB was empty): customers, flights, bookings, pending_actions. Writes are prepare → `commit_action`
(CONSTRAINTS #7); commit is idempotent via the pending row. Port 8765 (8010 is taken locally). New deps `mcp`,
`psycopg`, `python-dotenv` were implied by the owner's request. Caveat: local `DATABASE_URL` uses the `postgres`
superuser; use a limited role for anything shared. Not yet wired into voice-gateway; no RLS/tenant_id (single-tenant demo).

## 2026-12-23 — voice-gateway calls travel-mcp via a thin sync JSON-RPC client
Gateway tools now come from the MCP server: `tools/list` builds the Deepgram `functions`, `tools/call` runs them
(`tools/mcp_client.py`). Raw httpx instead of the `mcp` SDK client because travel-mcp is stateless and the bridge
already runs tools in a thread; `httpx` moved from dev to runtime deps. Enabled by `TRAVEL_MCP_URL`; unset = old mock
tools. Gateway-side guard: `commit_action` is refused unless `prepare_*` returned that id during the same call
(CONSTRAINTS #7). If MCP is down at call start, the call proceeds without tools.

### H-019 · 2026-12-24 · Admin console as static vanilla JS served by travel-mcp
The console lives in `apps/travel-mcp` (`admin_api.py` + `admin_static/`), mounted at `/admin/`. **Why:** travel-mcp
already owns the Postgres pool and the booking data, so one process serves it with no CORS and no new service. Plain
ES modules and hand-written SVG charts instead of Next.js (ARCHITECTURE §3.6) or Jinja + HTMX (HACKATHON-ARCHITECTURE
§4): zero new Python or npm dependencies (CONSTRAINTS #10) and nothing to build before deploy. **Rejected:** a chart
library (new dependency), a separate `apps/dashboard` (second deploy target inside a 30-hour build).
**Open:** fonts come from Google Fonts, a new external host; owner to approve or switch to system fonts.

### H-020 · 2026-12-24 · Call records schema and KPI definitions
`calls`, `call_turns`, `tool_calls` (003_calls.sql) carry `tenant_id` + RLS on `app.tenant_id`; the admin API sets it
per request. Tenant id `tenant_pride` (`ADMIN_TENANT_ID`); the gateway's mock seed still says `tenant_skybridge`, to be
aligned when phase 7 writes calls. KPI definitions used on the console: **resolved by Aria (containment)** =
booked + changed + cancelled + answered over all calls; **booking conversion** = booked over calls with intent
`new_booking`; **revenue** = fare of bookings created on calls; **latency** = median of per-call p50 and p95 of per-call
p95; **cost per call** = Twilio + Deepgram estimate stored per call. Demo data (`demo_seed.py`) is real rows, so the
live agent also sees demo flights; `--clear` removes all of it.

### H-021 · 2026-12-24 · Gateway posts call records to travel-mcp (no DB in the gateway)
The bridge feeds an in-memory `call_log.CallRecorder` (turns from `ConversationText`, latency from
`AgentStartedSpeaking.total_latency` or time since the caller's turn, tool name/args/result/duration) and an
`HttpCallSink` posts `start` and `end` to travel-mcp `/internal/calls/{id}/…` as background tasks. **Why:** travel-mcp
owns the database; the gateway gains no Postgres driver (CONSTRAINTS #10) and never waits on storage (CONSTRAINTS #5).
Redaction of long digit runs, emails and name/email/phone tool args happens in the gateway before anything leaves
(CONSTRAINTS #4); the caller number is masked in the webhook. Outcome and intent are derived from the tool trail
(commit after prepare_* → booked/changed/cancelled; otherwise answered or abandoned; exceptions → failed; no
`transferred` until handoff exists). Auth: `INGEST_TOKEN` header, or loopback only when unset. **Rejected:** writing
from the gateway straight to Postgres (new dependency, DB credentials in the voice process); posting every event live
(more requests per call for a console that only needs live/ended for now). **Open:** gateway tenant id is
`tenant_skybridge` (mock seed) while the console filters as `tenant_pride` (H-020); harmless under the superuser,
must be aligned before RLS is enforced.

### H-022 · 2026-12-24 · Merge PR #2: one database and one tool path, owned by `packages/travel-core`
PR pranay202/travel.voice.ai#2 (Likita, `travel-core`) was merged with a real merge commit, so its author and date stay
visible. It overlapped three things already built: Deepgram handling (`voice-gateway/bridge.py` +
`agent_config.py`), tools and confirmation (`voice-gateway/tools/*`, the in-memory mock, `travel-mcp/tools.py`), and
storage (travel-mcp's separate `pride_travels` DB plus its `calls` tables). Owner direction (2026-12-24): combine both,
**booking references are generated, never asked**, callers give their **full name**, **one database, no redundancy**.

- **travel-core is the base** (moved to `packages/travel-core`): its schema has tenant_id + forced RLS on every table
  (pride_travels had none, against CONSTRAINTS #2), a per-call verified-booking lock, a spoken-yes check from the
  transcript, quotes that must not move between read-back and commit, and idempotency keys. pride_travels added what
  travel-core lacked, folded in by `migrations/002_unified.sql`: customers, flight search, and new bookings
  (`search_flights` → `prepare_booking` → `commit_booking`) whose 6-character reference the mock generates from an
  alphabet without 0/O/1/I. Verification now matches the first **and** last name of a passenger.
- **The tool gateway runs inside the voice-gateway process; the MCP server is removed.** The consent check needs the
  live transcript, which a stateless MCP HTTP call never sees. Keeping MCP beside the gateway would have been a second,
  weaker path to the same data. `apps/travel-mcp` became `apps/console` (admin UI + read-only API only).
- **Supersedes H-021.** The gateway now writes call records straight to Postgres through travel-core (the
  conversation that runs the tools also writes `conversations`, `call_turns` and `tool_calls`). H-021 rejected that
  for adding a driver and DB credentials to the voice process. Both now exist anyway because the tool gateway needs
  them (asyncpg arrived with the PR). DB credentials are not tenant secrets (CONSTRAINTS #3), and nothing waits on
  storage in the audio path: audit rows are background tasks and the record is written after hang-up
  (CONSTRAINTS #5). The HTTP ingest hop, `INGEST_TOKEN` and `call_log.py` are gone.
- **Tenant identity from the database:** `tenant_numbers` + a `resolve_tenant()` SECURITY DEFINER function replace the
  Python dict. It's the one read that crosses tenants, and it returns a single id. Also resolves H-020's open item:
  the console and the gateway both see `skyline` now (`tenant_skybridge` / `tenant_pride` are gone).
- **One uv workspace** (root `pyproject.toml`, one `uv.lock`), shared pytest fixtures in `travel_core/testing.py`,
  `travel-core` CLI as the only place that migrates and seeds (`seed --history` replaces `travel_mcp.demo_seed`).
- **Also fixed on the way:** `MAX_CONCURRENT_CALLS` existed but was never enforced (now the webhook answers "lines
  busy"); `silence_hangup_seconds`, `twilio_account_sid` and the `jinja2` dependency were unused (removed); the
  console hard-coded "Pride Travels"/"Aria"/INR (now read from the tenant row, prices in the tenant's currency); the
  redactor now catches 8+ digit runs (phone numbers), not only 12+; a failed Deepgram start or a mid-call drop now
  closes the call record as `failed` instead of leaving it live; TwiML speaks a closing line after `<Connect>` so a
  capped or failed call doesn't end in silence.
- **Rejected:** keeping pride_travels as the store (no RLS, surname-only checks, weaker consent); keeping MCP
  read-only beside the gateway (two tool surfaces to keep in step); a second Postgres driver for the console (it uses
  travel-core's asyncpg pool and `tenant_tx`, so RLS applies to it as well).
- **Proposed, needs owner OK (BUSINESS.md):** the Flex fare costs 1,500 INR more than Saver for new bookings
  (`supplement` column); demo tenants are travel-core's Skyline Airways (+15708322674) and Harborline Travel
  (+15550100000) instead of Skybridge / Pride Travels.

### H-023 · 2026-12-24 · One `.env` at the repository root
`travel_core/env.py` `load_env()` finds the nearest `.env` walking up from the working directory and loads it without
overriding real environment variables. The `travel-core` CLI, the voice-gateway `Settings` and the console server all
call it, so `DATABASE_URL` and the keys live in one file whichever folder a command runs from. **Why:** after H-022
the three entry points share one database, and the CLI read only the shell environment (`uv run travel-core migrate`
failed with "Set DATABASE_URL first") while each app read its own `.env`: three copies of the same URL that could
drift. python-dotenv moved from the console to travel-core (already an approved dependency). The two app
`.env.example` files became one root `.env.example`. **Rejected:** a `--database-url` flag (still a second place to
keep it), pydantic-settings `env_file` per app (the copies stay).

### H-024 · 2026-12-25 · Root README in plain language, diagrams in Mermaid
The repository root gets a `README.md` that explains the whole pipeline for a non-specialist: who does what, how one
call flows, how the Deepgram Voice Agent listens/thinks/speaks, which models run and why (H-003, H-007), the tools,
the safety rails, tenancy, the call record and the console.
**Why:** both hackathons need a public README (DUAL-SUBMISSION-PLAN.md), the repo had none
at the root, and the sub-package READMEs assume the reader already knows the stack. Facts were taken from the code
(not the plan docs), cross-checked with an Understand-Anything knowledge graph (`.ua/`). **Why Mermaid:** GitHub
renders it inline, it diffs as text and needs no export step (unlike the diagram-design/archify HTML in
`docs/diagrams/`, which are 1 MB+ each); all eight diagrams were render-checked with Mermaid 11. **Rejected:** linking
to the existing archify diagrams (they show the post-hackathon LiveKit platform, not the current build).

### H-025 · 2026-12-25 · Trip packages through a supplier hop, not shared rows
A trip sold by Harborline is assembled from reservations held in Skyline's, Lumen's and Roadway's own tenant rows.
`travel_core/tools/suppliers.py` (`SupplierHop`) is the only code that passes a tenant id other than the call's own to
the backend; it checks the seller's `travel_suppliers` row, and the backend checks the supplier's `partner_grants` row
inside the supplier's own transaction, then the hop writes a `supplier_calls` audit row in the seller's tenant
(fire-and-forget). **Why:** owner chose approach B (spec): RLS policies stay untouched and no query sees two
tenants; the cross-tenant step mirrors an agency calling a hotel's booking system. CONSTRAINTS #2 is amended to say
exactly this. **Rejected:** widening RLS with partner grants plus a SECURITY DEFINER write function (one policy mistake
leaks every inventory table); one shared catalogue with no tenant (breaks CONSTRAINTS #2). Hotel/car writes keep their
idempotency key on the reservation row (unique per tenant), because `travel_writes` is tied by FK to `travel_bookings`.
A package commit writes supplier items first and the seller trip last; a refused item voids the items already made
under the same confirmation (free, 30 minutes) so no partial trip is left behind.

### H-026 · 2026-12-25 · Everything in INR; ₹999 service fee per traveller per new trip
Owner decisions 2026-12-25 (BUSINESS trip rules 1–10). Every tenant prices in INR minor units, so a trip total is a
plain sum with no conversion. The service fee is a per-seller setting (`tenants.service_fee_per_traveller`, 0 =
none), not code, so another seller can charge differently and Skyline's direct sales charge nothing. It is stored on
the seller's trip row only (suppliers never see it), refunded only when the trip is cancelled because an airline
cancelled a leg, and never charged when a package is voided at commit.

### H-027 · 2026-12-25 · Delete and rebuild the seed around four tenants
Owner decision 2026-12-25: the Skyline-domestic / Harborline-USD seed is replaced. `travel-core seed` rebuilds
harborline (seller, owns +15708322674), skyline (daily New York → Paris → Rome → New York schedule for day +1…+60),
lumen and roadway, plus six seeded Harborline trips with fixed references for the voice test script. Live
`conversations` rows (`source = 'live'`) are kept; they hold no FK to bookings.

### H-028 · 2026-12-25 · Demo history on the seller; console sales vs reservations
Demo history moved to Harborline and writes the seller's rows only: demo trips (`D0xxxx` references, which real
references can never be, since the alphabet has no 0) whose items point at `DEMO-…` confirmations that exist at no
supplier; demo flights live in memory, described in item summaries. **Why:** the plan's rule that demo history never
writes a supplier's rows, and a clear() that can never hit a real trip. The console's money and booking views read
one "sales" union per tenant: its direct flight bookings plus its trips (value = Σ item `amount_paid`, net of
refunds, + service fee unless refunded). A leg Skyline supplied for a Harborline trip is Skyline's reservation, not
its sale, so it shows on the new Reservations page (`sold_by`, `seller_reference`) and not under Bookings. A trip
item's `amount_paid` tracks what the seller actually took (change +due −refund, cancel −refund), so revenue needs
no refund table. **Rejected:** counting supplier legs as supplier sales (double-counts one trip across tenants'
revenue); a refunds table (more state for the same number).

### D-014 · 2026-12-26 · Diagrams: one stdlib generator, plain SVG, no tool branding
All six diagrams in `docs/diagrams/` are now drawn by `build_diagrams.py` (Python stdlib, explicit coordinates) as
plain SVG plus a thin HTML wrapper, and show the built system plus the Dora platform design instead of the LiveKit
roadmap. **Why:** owner asked to rebuild them for the current plan, strip archify and other tool branding/watermarks,
and make the type readable to architecture-diagram norms. The old files used 7–9 px text and ~1.2 MB of tool chrome
per archify page. New type scale: 28 px title, 17 px node titles, 14 px minimum for body and edge labels, dark text on
light tints (contrast > 9:1), system fonts only; the HTML never scales below 86 % of native width, so text stays ≥ 12 px.
The script estimates every label's width and warns when one may overflow its box. **Rejected:** keeping archify /
diagram-design (branding, tiny type, regeneration depends on globally installed tools); Graphviz or Mermaid
(new dependency or CDN script, less control over label placement). **Supersedes:** D-013.

### H-029 · 2026-12-26 · Dora is the platform's agent; Harborline folds into it
**Owner decisions 2026-12-26** (spec `2026-12-26-dora-platform-console-design.md`): one agent, Dora, owned by the
platform; tenants supply services and have no agent; Harborline (already the aggregator) becomes the platform
account. Built as a rename (`harborline` → `platform`, `tenants.kind`), not a non-tenant platform, so the trip machinery,
hop and grants work unchanged. Migration 004 folds an existing Harborline account (FK triggers off for the move, so a
superuser migration login is required there) and deletes call records answered by a supplier's own agent (stale under
the new model; owner asked for stale data to go). Inbound greeting drops the company name. **Rejected:** a platform
without a `tenants` row (rewrites trips, gateway and RLS for the same behaviour).

### H-030 · 2026-12-26 · Stale seed out: direct supplier sales become platform trips
No call reaches a supplier, so Skyline's nine direct bookings were unreachable data. They are now flight-only platform
trips with the same references (the voice script keeps its names); tests of the direct-sale backend path, which the hop
reuses, run on a test-only `skyline_direct` fixture (lent agent + bookings in `travel_core/testing.py`). Supplier
policies (baggage, check-in, city tax) were also unreachable: `lookup_policy` now reads them through the hop (grant
checked in the supplier's transaction); a policy look-up is not counted as a "mention" of the supplier.

### H-031 · 2026-12-26 · Partner call rows + money rules computed on read
The tenant view of a call is a `partner_calls` row written into the supplier's own tenant at hang-up (spec approach A),
so a tenant view never reads the platform's rows. The row carries the supplier's minute share (it cannot be derived from
the supplier's rows alone). P&L is computed on read from BUSINESS.md money rules with constants in
`travel_core.billing`; nothing is invoiced. Tenant income uses the price held, net of the refund the cancel write
recorded, plus change fees from write results; write results now keep the supplier's `fee` so change fees trace to a
row. **Rejected:** stored daily P&L tables (stale, more state).

### H-032 · 2026-12-26 · Console reads one tenant at a time, audited per request
Platform pages loop over the platform and each supplier (one `tenant_tx` each) and merge in Python; each request that
reads a supplier writes one `platform_reads` row in that supplier. A tenant URL must name one of the platform's own
suppliers. The platform account is found with `platform_tenant()`, a single-id SECURITY DEFINER function like
`resolve_tenant()`. `ADMIN_TENANT_ID` is removed. **Rejected:** a BYPASSRLS console role (every console bug becomes a
cross-tenant leak); materialised cross-tenant tables. Cost accepted: N+1 queries per page (N = 3 suppliers).

### H-033 · 2026-12-26 · Dora's prompt carries today's date and the landing-day rule
Found on the first live call through the real Deepgram agent: the model has no clock and searched "January 10th" in a
past year; on a trip with an overnight flight it put the hotel and car on the departure day. The prompt now states
today's date (IST) and says check-in / pickup start on the day the flight lands unless the caller asks otherwise.
Also from the calls: `lookup_policy` keeps every match (max two per source) instead of a cap of three that dropped the
hotel's answer.

### H-034 · 2026-12-26 · Console RBAC: two roles, `console_auth` DB role, server-side sessions
Owner decision D1: only `platform_admin` and `tenant_user` for now. Sessions are opaque random tokens in an `HttpOnly`,
`SameSite=Strict`, `Path=/admin` cookie; only the SHA-256 is stored and every request re-reads the user row, so
disabling a user or changing a password ends their sessions at once (chosen over signed JWTs, which cannot be revoked
without a deny list). scrypt from the standard library (no new dependency). Identity tables belong to a separate
`console_auth` role with no grant for `travel_app`, so a bug in tenant or gateway code cannot read password hashes.
A tenant user's tenant comes from the membership row; other tenants answer 404 (not 403) so tenant ids cannot be
probed. CSRF: `X-Console: 1` header plus an Origin check on top of `SameSite=Strict`. `ADMIN_PASSWORD` is removed.
Login UI (2026-12-26): one sign-in screen, `body[data-auth]` shows only the screen that matches, a 401 from any call
returns to it and clears the view; tenant users see only their own workspace (the server enforces it regardless).

### H-035 · 2026-12-26 · Excerpts: a write-time copy per supplier, purged on switch-off
Owner decision D3. The excerpt is copied into the supplier's own `partner_calls` row at hang-up (in its own
transaction, like the rest of the row) rather than read live from the platform's transcript: a tenant query then never
touches platform rows (CONSTRAINTS #2). Windows: the caller turn before and the agent turn after each hop to that
supplier, ≤ 12 turns × 300 chars, redacted, skipping turns within 20 s of a contact tool or with anything masked.
Switching off purges the copies; the tenant API also hides the field while off (covers a hang-up racing the purge).
Accepted risk: a window can mention another part of the same trip.

### H-036 · 2026-12-26 · Delivery: outbox + courier in the gateway, code check, Telegram deep link
Owner decisions D2, D4–D7. Messages are rows in `traveller_messages` with a unique `dedupe_key` (a retried close or a
repeated tool call never queues twice); the courier leases rows (`FOR UPDATE SKIP LOCKED`), re-checks scope and the
allowlist at send time, and runs as a task in the voice-gateway process (SMTP in a worker thread, Telegram long poll:
no public webhook to secure) or standalone with `travel-core courier`. Email is confirmed by a 6-character code read
back on a call (proves the caller reads that inbox); Telegram by a one-time `t.me` link sent to the confirmed email
(chosen over a share-contact flow, which proves only a phone number). Bodies are scrubbed after send.
Fix found by the step-8 tests: `commit_contact` now writes the verified trip to the call row at once, so a Telegram
link opened before hang-up still gets the trip summary (before, `booking_reference` was only set at close).

### H-037 · 2026-12-26 · Redact spoken emails, only when the last part is a known TLD
Callers say "john dot smith at gmail dot com". `redact()` masks that pattern (and spelled letters) only when the final
"dot …" part is a known top-level domain, so "lands at nine dot thirty" stays readable in transcripts. A heuristic:
turns near contact tools are also kept out of supplier excerpts as a second guard.

### H-038 · 2026-12-26 · "Talk to Dora" web page: its own app, straight to Deepgram
Owner request: let travellers use the agent without a phone, **as an addition; the Twilio path stays**. Built as
`apps/traveller` (port 8020), so `apps/voice-gateway` and `packages/travel-core` are unchanged and either can be stopped
or capped alone. Chosen over the Twilio Voice JS SDK (H-013), which still needs a Twilio account, a token endpoint and
the tunnel, and adds phone-quality audio; that option stays open. Chosen over the browser talking to Deepgram directly:
the tools, consent rule and tenant must stay on our server, and so must the API key.
- **Same rules:** one `VoiceAgentSession` and one `Conversation` (direction `browser`, tenant from `platform_tenant()`,
  never from the page). A typed message goes in as `InjectUserMessage` and comes back as a user turn, so a typed "yes"
  passes the same consent check as a spoken one.
- **Prompt:** the page appends its own short note (cards are visible, typing is possible). Not in core, because a Twilio
  browser call is also direction `browser` and shows no cards.
- **Cards** are built field by field from tool results; confirmation ids, offer ids, instructions and contact-tool
  results never reach the page. A price button only sends a sentence: it cannot book.
- **Audio:** 16-bit PCM, 24 kHz both ways; the microphone is resampled in an AudioWorklet (Firefox refuses a microphone
  on a context with another rate).
- **Abuse:** the page is open to anyone who can reach it and spends credit, so: Origin must match Host, allowed host
  names, kill switch, 2 at once, 10 minutes each, 20 starts per hour per address (in memory, one process). Before a
  public launch, review these numbers and note that behind a proxy the address is the proxy's unless uvicorn is told to
  trust its forwarded headers.

### H-039 · 2026-12-26 · Traveller accounts: sign-in by emailed code, no passwords
Owner request: travellers "login to the portal, talk to dora, and complete the booking", tracked in the dashboard.
- **Code instead of password:** it proves the inbox, which is what CONSTRAINTS #14 needs before any trip data is
  emailed, so the first web booking can be confirmed at once. No reset flow, no new vendor or dependency.
- **`traveller_auth` role** (migration 006, same split as H-034): codes and sessions are hashes that `travel_app` cannot
  read, so nothing the agent reaches can forge a sign-in. `traveller_accounts` is readable by `travel_app`, never
  writable. The browser holds a challenge id, so a stranger asking for codes cannot use up someone's tries.
- **Who a conversation belongs to** comes only from the session cookie: `start_conversation(customer_ids=…)`. A
  signed-in traveller opens their own trips without the name check, stays themselves when they open another trip with
  its reference and a name, and changes to that trip are emailed to its owner.
- **Joining phone trips is strict:** only records whose first confirmed email is this address and that carry no other.
  An address merely spoken on a call proves nothing; otherwise anyone could plant an address and read trips.
- **Contacts of an account cannot be added by phone** (`account_holder`): booking with someone's address links the call
  to their record (rule 7), which must not let a caller redirect the account's emails.
- **No foreign key from accounts to customers:** the demo reset deletes customers; the account makes its record again.

### H-040 · 2026-12-26 · Booking confirmation queued at commit, one email per trip version
Before, the trip email waited for hang-up and only went to a contact verified earlier. `commit_booking` now queues it at
once (`booking_confirmation`) and tells Dora whether it was sent, so she says so or asks for an address. The dedupe key
is trip + version + contact, so hang-up repeats nothing but still sends a changed or cancelled trip. A failure to queue
never turns a made booking into an error. New tool `send_trip_email` sends it again on request (once per call and
version). The traveller app runs its own email-only courier: web confirmations do not depend on voice-gateway, the outbox
lease keeps the two apart, and Telegram stays with the one process that polls it. Web conversations send no transcript
email, because the traveller reads the transcript on the page.

### H-041 · 2026-12-26 · Nagpur ⇄ Bangkok sells as two legs each way through Delhi
Owner asked for a bookable Nagpur → Bangkok trip and chose "via Delhi" over direct flights. Nagpur has no direct
Bangkok service, so the seed carries feeders NAG ⇄ DEL (SK401/403/405, SK402/404) and long legs DEL ⇄ BKK
(SK411/413/415, SK412/414), every connection in Delhi over two hours, so all four legs sell inside one trip on the
same multi-item path the New York → Paris → Rome demo uses. Inventory only: `seed.json` rows (three airports, ten
flights, four hotels, five cars) plus a Thailand line in three existing policies and the route in
`demo_history.ROUTES`. No code, no new tenant, no new fare class or rate plan; the ₹999 service fee is charged once
per traveller as everywhere else. Reference call (day 21 out, day 25 back, Standard, Lumen Sukhumvit 4 nights
Flexible, Roadway Economy 4 days Flexible) reads back **94,999 INR**, pinned by
`test_scenario_new_traveller_books_nagpur_to_bangkok_via_delhi`. Design:
`docs/specs/2026-12-26-nagpur-bangkok-via-delhi-seed-design.md`.

### H-042 · 2026-12-27 · Hosting stays one e2-micro VM, with written limits
Owner asked to reconsider CONSTRAINTS #10 for the most sustainable, cheapest option. The workload decides it: the
apps must run all the time (the outbox courier and Telegram polling never sleep), Twilio Media Streams hold a
websocket for the whole call, Postgres has to live somewhere, and traffic is a few demo calls a day.
- **Kept: Google Cloud e2-micro, `us-east1`.** Free tier, already approved, no new vendor; `us-east1` is in the free
  regions and nearest Twilio's default media region (Ashburn) and Deepgram. Expected cost $0 to ≈$4/month: Google's
  free-tier page says the external IP is free, third-party guides report ≈$3.65/month for an in-use IPv4, so the
  budget alert sits at $5. The 1 GB free egress covers roughly 700 call-minutes at ≈1.4 MB/min (HACKATHON-ARCHITECTURE).
- **systemd, not Docker Compose** (changes HACKATHON-ARCHITECTURE §7): 1 GB RAM has to hold Postgres plus three
  Python apps, and the Docker daemon would take memory for nothing on one box. 2 GB swap file; Postgres tuned small
  (`shared_buffers` 64 MB, `max_connections` 20). Deploys ship `git archive HEAD`, so `.git` never reaches the VM.
- **Rejected:** Cloud Run + Cloud SQL (Cloud SQL alone costs more than the whole VM, and scale-to-zero stops the
  courier and Telegram polling); Oracle Always Free (more RAM, but idle instances can be reclaimed and its free Arm
  allowance was reportedly cut in 2026, so not dependable); Hetzner (best paid value at ≈€4–5/month, but a new
  vendor).
- **Growth path:** resize the same VM to e2-small (≈$12/month) if memory runs out; ask first, per CONSTRAINTS #10.

### H-043 · 2026-12-27 · First GCP deployment: `deploy` tag, plain seed, peer-auth Postgres
Carries out H-042. Owner choices: deploy the `deploy` tag (annotated, on `main` @ `276b423`); a fresh database with
`travel-core migrate` + `travel-core seed` only (supplier inventory and 15 trips, **no** `--history`, nothing copied
from local); point +15708322674 at the VM; keep a static IP and accept a possible ≈$3.65/month IPv4 charge.
- **Budget alert ₹85 (≈$1 at BUSINESS's ₹85/USD), not H-042's $5:** the owner asked for $1; the billing account is in
  INR, which is why `--budget-amount=1USD` was refused.
- **Hosts:** `dora.` / `console.` / `voice.34-75-118-95.sslip.io`, one per app, so no path rewriting and each app keeps
  its own `/health` and `/static`.
- **DB login `travel` is a Postgres superuser, reachable only over the unix socket by the OS user `travel` (peer
  auth, no password anywhere).** Same as local dev: migration 004 sets `session_replication_role`, and migrations
  grant the roles they create to `current_user`. Tenant queries still run as `travel_app` etc. via `SET LOCAL ROLE`.
  **Accepted cost:** a bug in app code holds a superuser connection; splitting a migration login from a
  non-superuser app login is the follow-up if this host outlives the hackathons.
- **`WEB_ALLOWED_HOSTS` also names `127.0.0.1`** so `deploy.sh` can check `/health` on the VM; the port is bound
  to localhost, so only processes on the VM can use that name.
- **Postgres 18 from PGDG** (matches local 18.7 that the tests run on), not Ubuntu's 16; **Caddy from Ubuntu's
  repository** (no extra apt source); uv pinned to 0.12.23 (the lockfile's version).
- **Infra files are not in the `deploy` tag.** `infra/` lives in the working tree until the owner says to commit.
- **Cost settled 2026-12-27 (owner: "everything no cost"; lives a day, a week at most).** Google's VPC pricing bills
  an in-use external IPv4 at $0.005/h and the Free Tier page does not waive it; everything else here is inside the
  Free Tier (only e2-micro on the billing account, 30 GB pd-standard, <1 GB egress). No $0 way round it on GCP: no
  public IP means no outbound internet, and Cloud NAT costs more. A week ≈ $0.84 ≈ ₹71, under the ₹85 alert, so the
  VM stays and is **deleted when the owner is done** (ROLLBACK.md "Remove everything"). Never detach the static IP
  while keeping it reserved: unattached it bills at $0.01/h. Oracle Always Free (true $0) was not worth a new vendor
  for one week.

### H-044 · 2026-12-27 · Live web page open to anyone; diagrams drawn from the code
- **Sign-in is open.** Owner: "for browser agent, don't keep it invite only." `DELIVERY_ALLOWLIST` emptied on the VM
  and locally (the 2026-12-26 owner decision to empty it had not been applied). No code change: empty already means
  anyone (`Allowlist.parse("")`). CONSTRAINTS #14 still holds: trip data goes only to verified contacts, the first
  email to a new address carries only a code. **Accepted cost:** anyone who signs in can spend Deepgram credit, bounded
  by the per-IP / hourly / concurrency caps and the `WEB_TALK_ENABLED` kill switch.
- **Diagrams follow the code, not a spec.** They had drifted after the Dora spec (no web page, Basic auth, ERD at 004,
  a Twilio browser call that was never built). They now name their sources as the apps and migrations; orange NEW =
  added since 2026-12-26 (ERD: migrations 005–006 only). **Rejected:** a generated diagram from a layout engine; the
  stdlib script with fixed coordinates stays reviewable in a diff and keeps the label-fit check.


### H-045 · 2027-01-02 · Drop the README's hackathon history
The owner removed the README's "Hackathon history" section and every note that work was prebuilt before the
Cosmicraft window. CONSTRAINTS #12 and H-017 are retired and the CHECKLIST row that checked the section is gone.
Commits still carry their real dates. **Accepted cost:** the README no longer answers Twilio's "explain how the project
changed" question (DUAL-SUBMISSION-PLAN §2), so the Devpost text has to cover it if Twilio asks. **Status:** Accepted
(owner).
