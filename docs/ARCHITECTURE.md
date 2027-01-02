# travel.voice.ai — Architecture

> Status (2026-12-27): the **hackathon build is live** (sections below, up to "Diagrams"). From "1. What we are
> building" on, this document is the post-hackathon platform roadmap (LiveKit etc.), not what runs today.
> Hackathon design notes: [HACKATHON-ARCHITECTURE.md](HACKATHON-ARCHITECTURE.md) (Twilio Voice AI Hackathon,
> submit by 2027-01-25).
> Diagrams live in [`docs/diagrams/`](diagrams/). Decisions and their reasons live in [`DECISIONS.md`](DECISIONS.md).

## Built in the hackathon cut: multi-tenant trip packages (2026-12-25, H-025…H-028)

Four seeded tenants in one database, each under the same row-level security: **Harborline Travel** (seller; owns
the phone number, the customer, the trip and the trip reference; charges a ₹999 per-traveller service fee),
**Skyline Airways** (flights; also sells its own flights directly), **Lumen Hotels** and **Roadway Rentals**. A trip
is a seller-side row (`travel_trips` + items) pointing at reservations held in each supplier's own rows.

```
caller ─▶ voice-gateway ─▶ Conversation (tenant = seller) ─▶ TripTools ─▶ SupplierHop ─▶ backend(tenant = supplier,
                                         │                               │   seller=…)   checks partner_grants in the
                                         ▼                               ▼               supplier's own transaction
                                   TripStore (seller rows)     supplier_calls audit (seller rows)
```

The hop (`travel_core/tools/suppliers.py`) is the only code that passes a tenant id other than the call's own; it
needs both the seller's `travel_suppliers` row and the supplier's `partner_grants` row, and no query ever sees two
tenants (CONSTRAINTS #2 amendment). A package commit books supplier items first and writes the seller trip last;
a refused item voids the items already made (free, 30 minutes). Detail: FLOW.md H8, the spec in
`docs/specs/2026-12-25-multi-tenant-trip-packages-design.md`.

## Built 2026-12-26: Dora, the platform agent, and the platform console (H-029…H-033)

- **One agent, owned by the platform.** The `platform` tenant (kind `platform`, travel.voice.ai) owns the number, Dora,
  the calls, customers and trips. Suppliers (kind `supplier`: Skyline, Lumen, Roadway) have no agent;
  `ToolGateway.start_conversation` refuses them (`NoAgent`).
- **Supplier's copy of a call.** At hang-up `Conversation.close()` turns the hop's in-memory record (which actions
  succeeded at which supplier) into one `partner_calls` row per touched supplier, written in that supplier's own
  tenant: actions, its confirmations, traveller names, billable flag and its share of the per-minute charge
  (`travel_core.billing`). That row is all a supplier ever sees of a platform call.
- **Console = platform super-admin path.** `apps/console`: `admin_api` (core: period, page, `Reader`), `money`
  (P&L rules in SQL), `platform_api` (`/admin/api/platform/*`), `tenant_api` (`/admin/api/tenant/{id}/*`). Every query
  is one tenant's RLS transaction; platform pages loop over the platform and each supplier and merge in Python; every
  request that reads a supplier writes a `platform_reads` row there. The platform account is found with
  `platform_tenant()` (SECURITY DEFINER, single id). The UI has a workspace switcher, a date range kept in the URL,
  and one pager for every list.

## Built 2026-12-26: console logins, tenant call excerpts, traveller delivery (H-034…H-037)

- **Who signs in.** `console_users` (role `platform_admin` on the platform, or `tenant_user` on one supplier; a
  trigger keeps role and tenant kind consistent), `console_sessions` (token hashes only), `console_audit`. These belong
  to the `console_auth` database role; `travel_app` has no grant. `travel_core.access` holds hashing, lockout and
  sessions; `apps/console/.../auth.py` the login routes and the `principal` / `require_platform` / `csrf`
  dependencies. The UI has a sign-in screen and pins a tenant user to its own workspace (the API enforces it anyway).
- **Excerpts.** `partner_settings` (platform-owned, one switch per supplier). When on, hang-up copies a short redacted
  excerpt into the supplier's `partner_calls.excerpt`; switching off purges it.
- **Traveller delivery.** `travel_core.delivery`: `contacts` (normalising, codes, link tokens), `store` (contacts and
  the `traveller_messages` outbox, all in the platform's tenant under RLS), `courier` (SMTP + Telegram Bot API). Dora's
  tools `save_contact` → `commit_contact` → `confirm_contact_code` queue messages; `Conversation.close()` queues
  transcripts; the courier runs inside the voice-gateway process (or `travel-core courier`) and never on the audio path.
  New outside services: Gmail SMTP and the Telegram Bot API (owner-approved, CONSTRAINTS #10).

## Built 2026-12-26: the "Talk to Dora" web page and traveller accounts (H-038…H-040)

- **Second way in, no Twilio.** `apps/traveller` serves one page: sign in by an emailed code (`/api/auth/*`), then
  talk or type to Dora over `WS /talk`. `Talk` opens the same Deepgram agent with browser audio and calls the same
  `ToolGateway` / `Conversation` as the phone Bridge (`direction = browser`), so verification, consent, tenant
  isolation and call records are shared. Origin check, sign-in, kill switch and caps guard the Deepgram spend.
- **Accounts.** `traveller_accounts`, `traveller_login_codes`, `traveller_sessions` (migration 006) belong to the
  `traveller_auth` role; `travel_app` may only read accounts. Bookings are tied to the account's customer; the booking
  reference is emailed at commit (`delivery.email_trip`) from web and phone. The web app runs an email-only courier.
- **Who can sign in:** anyone, while `DELIVERY_ALLOWLIST` is empty (it is, locally and on the VM, since
  2026-12-27). When set, only those addresses get a code or any email (CONSTRAINTS #14).

## Hosting (2026-12-27, H-042, H-043)

One Google Cloud e2-micro VM (`travel-voice`, `us-east1-b`, free tier) runs Caddy → the three apps under systemd →
Postgres 18 on the same box. One `sslip.io` host per app: `dora.` (traveller), `console.`, `voice.` (Twilio
webhooks + `wss /media`). Code arrives by `git archive` (`infra/deploy.sh`), never as a git checkout. Detail:
[features/FEATURE-gcp-deployment.md](features/FEATURE-gcp-deployment.md).

## Diagrams

Redrawn 2026-12-27 against the code (apps, migrations 001–006). They show the **built hackathon system**; orange
NEW marks what was added from 2026-12-26 (Dora, console logins, traveller delivery, the web page; in the ERD only
migrations 005–006). Not the LiveKit roadmap below; the roadmap diagrams are in git history before 2026-12-26.

| # | Diagram | File |
|---|---|---|
| 1 | System overview: phone (Twilio → voice-gateway) and web (apps/traveller) into one Deepgram agent, travel-core incl. delivery, console with logins, Postgres tenants, hosting | [01-system-overview](diagrams/01-system-overview.html) ([svg](diagrams/01-system-overview.svg)) |
| 2 | Inbound call with Dora, 28 numbered steps from dial to the booking email, `partner_calls` and the queued transcript; how the web path differs | [02-inbound-call-sequence](diagrams/02-inbound-call-sequence.html) ([svg](diagrams/02-inbound-call-sequence.svg)) |
| 3 | Tenancy and isolation: RLS per tenant, the hop, console read paths and their audits, the `console_auth` / `traveller_auth` login roles | [03-tenancy-isolation](diagrams/03-tenancy-isolation.html) ([svg](diagrams/03-tenancy-isolation.svg)) |
| 4 | Admin console: sign-in, platform_admin vs tenant_user, Platform and Tenant workspaces, Sharing | [04-console-user-flow](diagrams/04-console-user-flow.html) ([svg](diagrams/04-console-user-flow.svg)) |
| 5 | Platform and tenant P&L money rules | [05-pnl-money-rules](diagrams/05-pnl-money-rules.html) ([svg](diagrams/05-pnl-money-rules.svg)) |
| 6 | ERD: all tables after migration 006 | [06-erd](diagrams/06-erd.html) ([svg](diagrams/06-erd.svg)) |

All six are generated by [`diagrams/build_diagrams.py`](diagrams/build_diagrams.py) (stdlib Python, plain SVG, system
fonts, no branding); edit the diagram's function there and rerun it (see CHECKLIST.md).

## 1. What we are building

A **multi-tenant, real-time voice agent platform for the travel industry**. Travel businesses (OTAs, agencies,
tour operators, hotel groups, airlines' contact centres) are *tenants*. Each tenant gets AI voice agents that answer
phone calls and website voice chats, search/book/change trips through the tenant's own travel systems, and hand off to
a human when needed.

Three products sit on one platform:

| Product | Who uses it | What it does |
|---|---|---|
| **Voice agent runtime** | Travellers (callers) | Real-time conversation over phone (PSTN via SIP) and web (WebRTC). |
| **Management dashboard** | Tenant admins, QA reviewers, analysts; our platform ops | Configure agents, numbers, integrations; review every conversation (audio + transcript + tool calls); live monitoring; analytics. |
| **Test simulator** | Tenant admins, our engineers, CI | Simulated callers run scripted scenarios against an agent version; an LLM judge and deterministic checks score each run; publishing is gated on pass rate. |

Built on **[livekit/agents](https://github.com/livekit/agents)** (Python, v1.9.x at time of writing) with a
**self-hosted LiveKit** media stack. **Deepgram** and **AssemblyAI** provide speech-to-text; Deepgram Aura provides
text-to-speech.

## 2. System shape

Roadmap shape only (the built system is in [01-system-overview](diagrams/01-system-overview.html)).

```
 Caller (phone) ─► SIP trunk (Twilio/Telnyx) ─► livekit-sip ─┐
 Caller (web)  ─► Web widget (LiveKit JS) ───────────────────┤
                                                             ▼
                                   livekit-server (SFU)  ──dispatch──►  Agent workers (livekit-agents)
                                     │  egress → object store            │  STT: Deepgram ⇄ AssemblyAI (fallback)
                                     │                                   │  LLM  · TTS: Deepgram Aura
                                     ▼                                   │  tools ─► Tool gateway ─► GDS / tenant APIs
                               Recordings (S3/MinIO)                     │  events ─► Event bus (Redis Streams)
                                                                         ▼
 Dashboard (Next.js) ◄──► Platform API (FastAPI) ◄──► Postgres (RLS)  ◄── Ingest + post-call workers
                                ▲                                         (AssemblyAI batch transcript, LLM analysis)
 Simulator orchestrator ────────┘  dispatches agent-under-test + simulated caller into the same LiveKit
```

### 2.1 Planes

| Plane | Components | Scales with |
|---|---|---|
| **Media plane** | livekit-server (SFU), livekit-sip, livekit-egress, Redis (LiveKit routing) | Concurrent calls |
| **Agent plane** | Agent workers, simulated-caller workers, Tool gateway, Mock travel backend | Concurrent calls / sims |
| **Control plane** | Platform API, Config cache, Auth (OIDC), Vault | Tenants, admin traffic |
| **Data plane** | Event bus, Ingest workers, Post-call workers, Postgres, Object storage | Call minutes |
| **Experience** | Dashboard, Web widget | Users |

## 3. Components

### 3.1 Media (self-hosted LiveKit, Kubernetes)

- **livekit-server** — WebRTC SFU. Multi-node with Redis. Creates rooms, dispatches agent jobs to registered workers.
- **livekit-sip** — SIP ⇄ WebRTC bridge. One *inbound trunk* + *dispatch rule* per tenant phone number, created by
  the Platform API through the LiveKit server API. Outbound trunk for transfers and simulator phone tests.
- **livekit-egress** — Records each room as audio (OGG/Opus) to object storage under `tenants/{tenant_id}/recordings/`.
- **SIP trunk provider** (Twilio Elastic SIP / Telnyx) — external; owns the DIDs.

### 3.2 Agent worker (`apps/agent-worker`, Python, livekit-agents)

One image, registered with `agent_name="travel-agent"` (explicit dispatch). Stateless; any worker can serve any tenant.

Per job (`entrypoint(ctx: JobContext)`):

1. **Resolve tenant** from `ctx.job.metadata` (`tenant_id`, `channel_id`, `agent_version_id`), which only the
   Platform API writes (into the SIP dispatch rule or the web token's room config). Never from caller input.
2. **Admission**: reserve a concurrency slot in Redis (`tenant:{id}:active_calls`). Over quota → play overflow
   message / transfer to the tenant's fallback number.
3. **Load config**: `AgentVersion` from Config cache (Redis, fallback Platform API). Immutable once published.
4. **Start recording** (egress) and **build the session**:
   - `stt = stt.FallbackAdapter([deepgram.STT(model="nova-3", keyterm=…), assemblyai.STT(keyterms_prompt=…)])`
     — order is per-tenant/per-language config; travel keyterms (airport codes, airline/hotel names, city names,
     the caller's own booking names once known) fed to both providers.
   - `llm = llm.FallbackAdapter([...])` — provider-agnostic, see DECISIONS D-007.
   - `tts = deepgram.TTS(model="aura-2-…")` with tenant voice.
   - VAD = Silero; turn detection = LiveKit turn-detector (multilingual); preemptive generation on.
5. **Agent graph** (livekit `Agent` + handoffs): `Triage` → `Booking` | `ManageBooking` | `TravelInfo` → `HumanHandoff`.
   Each agent exposes only tools enabled in the tenant's `AgentVersion`.
6. **Stream events** (`conversation_item_added`, `function_tools_executed`, `metrics_collected`,
   `agent_state_changed`) to the Event bus — fire-and-forget, never blocking the audio loop.
7. **On close**: publish the `SessionReport` (`session.report.to_dict()`) as the authoritative record, release the
   concurrency slot.

**Payments are never spoken to the LLM.** Card capture uses a PCI-compliant path (SMS/email payment link or the SIP
provider's DTMF secure capture). See CONSTRAINTS.

### 3.3 Tool gateway (`apps/platform-api` module or own service)

Single egress point from agents to travel systems. The agent calls typed tools (`search_flights`, `hold_fare`,
`get_booking`, `change_booking`, `cancel_booking`, `get_fare_rules`, `search_hotels`, `send_payment_link`,
`lookup_policy`, `create_crm_case`). The gateway:

- resolves the tenant's **connector** (Amadeus / Sabre / tenant REST / CRM) and pulls credentials from **Vault**
  (`secret/tenants/{tenant_id}/integrations/*`) — agent workers hold no tenant secrets;
- enforces per-tenant rate limits, idempotency keys on writes (book/change/cancel), timeouts and PII redaction in logs;
- routes to the **Mock travel backend** when the conversation is a simulation.

### 3.4 Platform API (`apps/platform-api`, Python FastAPI)

Control plane and dashboard backend. Responsibilities: tenants, users/RBAC, agent configs (versioned
draft → published), channels (phone numbers / web widgets) and their LiveKit provisioning, integrations, knowledge
base ingestion, conversation query API, live-monitor tokens, simulator orchestration API, usage/billing, audit log,
LiveKit webhooks (room/egress events). Every request sets `app.tenant_id` on its Postgres transaction (RLS).

### 3.5 Conversation data pipeline

- **Event bus** — Redis Streams (one stream per event family, consumer groups). Upgrade path: NATS JetStream.
- **Ingest workers** — consume events, upsert `conversations`, `turns`, `tool_calls`, `usage_records` idempotently
  (key: `conversation_id` + `seq`). The final `SessionReport` reconciles anything lost in flight.
- **Live fan-out** — Platform API relays the stream to the dashboard over SSE for live transcripts.
- **Post-call workers** (after `egress_ended` webhook):
  1. **AssemblyAI async transcription** of the recording — diarized, PII-redacted "reference transcript".
  2. **LLM analysis** — summary, intent, outcome (booked / changed / info / transferred / abandoned), sentiment,
     QA scorecard, booking reference.
  3. **STT quality** — WER of the realtime provider transcript vs the reference → per-provider accuracy in analytics.
  4. **Tenant webhooks** (`conversation.completed`) to CRM.

### 3.6 Management dashboard (`apps/dashboard`, Next.js + TypeScript)

| Area | Features |
|---|---|
| Conversations | Filter by date, agent, channel, outcome, intent, sentiment, STT provider, simulation flag. Detail: audio player with synced transcript (realtime + reference), tool-call timeline, per-turn latency waterfall, summary, QA score, tags, export. |
| Live | Active calls, live transcript (SSE), listen-in (subscribe-only LiveKit token), supervisor takeover. |
| Agents | Prompt/persona editor, tools, languages, voice preview, STT order + keyterms, versions with diff, publish (gated by simulator). |
| Channels | Phone numbers (provisions LiveKit trunk + dispatch rule), web widget snippet + allowed origins. |
| Knowledge | Upload policies/FAQs → chunk → embed (pgvector) for `lookup_policy`. |
| Integrations | GDS / booking engine / CRM connectors; credentials go straight to Vault. |
| Simulator | Scenario library, suites, runs, version-vs-version comparison, "talk to this draft" browser test call. |
| Analytics | Volume, containment, transfer rate, AHT, booking conversion, latency p50/p95, cost per call, STT provider comparison. |
| Admin | Users and roles (owner, admin, editor, QA reviewer, analyst), audit log, usage. Platform super-admin: tenants. |

### 3.7 Test simulator (`apps/simulator`)

- **Scenario** = persona, opening line, facts, ordered caller behaviour, `agent_expectations` (natural language),
  deterministic `assertions` (tool called with args, mock backend end-state, latency/silence limits), `audio_profile`
  (voice/accent, background noise, 8 kHz telephony codec, barge-in behaviour), `userdata` (mock backend seed), tags.
  The YAML shape follows livekit-agents' `scenarios.yaml` (persona / instructions / agent_expectations) so suites stay
  portable to `lk agent simulate` if we ever move to LiveKit Cloud.
- **Three modes**
  1. **Text** — in-process `AgentSession` driven by a simulated-user LLM with mocked tools; uses livekit-agents'
     testing API (`session.run(user_input=…)`, `RunResult.expect`, `.judge(...)`). Seconds per scenario; runs in CI.
  2. **Audio** — orchestrator creates room `sim-{run}-{scenario}` on our LiveKit, dispatches the agent under test
     (`metadata: {tenant_id, agent_version_id, simulation_run_id, mock_tools: true}`) and a **simulated caller worker**
     (`agent_name="sim-caller"`, its own LLM + Deepgram/AssemblyAI STT + a different TTS voice + optional noise).
     Exercises STT, turn-taking, interruptions and latency. Recorded and stored like a real call (`channel=simulation`).
  3. **Phone** — the sim-caller dials the tenant's real DID through the outbound SIP trunk: end-to-end smoke test of
     trunk, dispatch rule and codec.
- **Verdict** = LLM judge (a different model than the agent) on transcript vs expectations **AND** deterministic
  assertions **AND** metric thresholds. Same AND-semantics as livekit's `SimulationContext` (a check can fail a run,
  never rescue it).
- **Repeats** per scenario (LLM non-determinism) → pass rate and flakiness per scenario.
- **Publish gate**: an `AgentVersion` can only be published if its required suite pass rate ≥ tenant threshold.

## 4. Multi-tenancy model

| Concern | Mechanism |
|---|---|
| Tenant identity on a call | Written by Platform API into the SIP dispatch rule / web token metadata. Worker trusts only job metadata. |
| Data isolation | `tenant_id` on every tenant-owned row + Postgres Row-Level Security; services set `app.tenant_id` per transaction. |
| Object isolation | `tenants/{tenant_id}/…` prefixes; signed URLs minted by Platform API after RBAC check. |
| Secrets | Vault per-tenant paths; only Tool gateway and Post-call workers read them. Optional BYOK for Deepgram / AssemblyAI / LLM. |
| Compute | Shared worker pool by default. Enterprise tenants get a dedicated pool: same image, `agent_name="travel-agent-{slug}"`, their dispatch rules point there. |
| Noisy neighbours | Per-tenant concurrency + minute quotas (Redis), Tool gateway rate limits, autoscaling on worker load. |
| Config isolation | Published `AgentVersion`s are immutable; each conversation records the exact version it ran. |
| Compliance | Per-tenant recording disclosure, retention days, caller-data erasure by phone hash, data region field. |
| Identity | OIDC provider with organisations = tenants (Zitadel suggested); roles via `memberships`. |

## 5. Latency budget (voice-to-voice, p50 target ≤ 800 ms)

| Stage | Budget |
|---|---|
| Endpointing / turn detection | 150–250 ms |
| STT final (streaming) | 100–200 ms after end of speech |
| LLM time-to-first-token | 250–350 ms (preemptive generation hides part of it) |
| TTS time-to-first-byte | 100–150 ms |
| Network / SFU | 50–100 ms |

Tool calls to GDS are slow (1–5 s): agents speak a filler line before slow tools; the gateway caches searches per call.

## 6. Data model

Planned roadmap schema below. The built schema (migrations 001–004) is drawn in
[diagrams/06-erd.html](diagrams/06-erd.html). Roadmap groups:

- **Tenancy & access** — `tenants`, `users`, `memberships`, `api_keys`, `audit_logs`
- **Configuration** — `agents`, `agent_versions`, `channels`, `integrations`, `kb_documents`, `kb_chunks`
- **Conversations** — `conversations`, `turns`, `tool_calls`, `recordings`, `conversation_analyses`, `usage_records`
- **Simulator** — `scenarios`, `scenario_suites`, `suite_scenarios`, `simulation_runs`, `simulation_results`

Simulated conversations are ordinary `conversations` rows (`channel = 'simulation'`, `simulation_run_id` set), so
the same dashboard views, analysis and metrics apply to tests and production.

## 7. Deployment

Kubernetes (Helm). Postgres via CloudNativePG, Redis, MinIO or S3, Vault, OIDC provider, OpenTelemetry → Prometheus /
Grafana / Tempo / Loki (livekit-agents emits OTel traces). LiveKit nodes need host networking / UDP port ranges and
should sit in the same region as agent workers and STT/LLM endpoints.

## 8. Planned repository layout

```
apps/
  agent-worker/       Python · livekit-agents · the travel voice agent
  simulator/          Python · orchestrator + sim-caller worker + judge
  platform-api/       Python · FastAPI · control plane, tool gateway, webhooks
  workers/            Python · ingest + post-call pipeline
  dashboard/          TypeScript · Next.js
  web-widget/         TypeScript · LiveKit JS client
packages/
  contracts/          event + tool schemas (shared)
infra/helm/           livekit-server, livekit-sip, egress, redis, postgres, minio, apps
docs/                 this file, DECISIONS, FLOW, CONSTRAINTS, BUSINESS, CHECKLIST, diagrams
```

## 9. Open questions

1. LLM provider and model (default proposal: Claude Haiku 5.5 for turns, larger model for post-call analysis).
2. Second TTS provider for fallback (Deepgram only today).
3. Which GDS / booking engines first (Amadeus Self-Service vs Sabre vs tenant-specific APIs).
4. Languages at launch (affects STT model choice: Deepgram nova-3 multilingual vs AssemblyAI language detection).
5. Payment capture route (payment link vs SIP DTMF capture).
6. Whether the simulator's audio/phone modes need to be offered to tenants at launch or only internally.
