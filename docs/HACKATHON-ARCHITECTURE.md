# travel.voice.ai — Hackathon architecture (Twilio Voice AI Hackathon)

> Status: written 2026-12-19 as the plan. **Built and live since 2026-12-27**; where this plan and the code differ
> (no browser call through Twilio: the web page is `apps/traveller`; Dora is one platform agent), the code,
> [ARCHITECTURE.md](ARCHITECTURE.md) "Built …" sections and [diagrams/](diagrams/) are current.
> This is the **current build target**. The full multi-tenant platform in [ARCHITECTURE.md](ARCHITECTURE.md) is the
> post-hackathon roadmap. Decisions are logged as H-001… in [DECISIONS.md](DECISIONS.md).
> **Cost rule (owner, 2026-12-19): use the cheapest or free option that the hackathon allows.** §2 shows the choices.
> This file doubles as the optional "architecture write-up" for the Devpost submission.
> **2026-12-22:** the same codebase is also entered in the Cosmicraft Labs AI Agent Hackathon (26–27 Dec). Its
> timeline, the browser-call path and the Twilio credit plan are in [DUAL-SUBMISSION-PLAN.md](DUAL-SUBMISSION-PLAN.md);
> its §6 replaces §9 below, and its §4 replaces the budget in §2.

## 0. The hackathon, in the terms that shape the design

Source: twilio.devpost.com and its Official Rules, read 2026-12-19.

| Fact | Consequence for the architecture |
|---|---|
| Must be a real-time voice agent on Conversation Relay or Agent Connect (recommended), **or Media Streams** or Elastic SIP Trunking. Any AI orchestrator is allowed. | **Twilio Media Streams** + **Deepgram Voice Agent API**: allowed, and the cheapest by a wide margin (§2). |
| Track 1 "Voice AI Agent": a hotline or agent that **does real work**; booking/support hotlines are named examples. | Track 1. The agent books, changes and rebooks trips against a backend, not just answers questions. |
| Four **equally weighted** criteria: Technological Implementation, Design, Potential Impact, Innovation/Idea. Stage One is a pass/fail check that the required Twilio APIs are used. Technological Implementation names all four Twilio products equally. | Each criterion maps to features in §3. Innovation asks to "go beyond a standard support bot", so the headline is a **proactive outbound disruption-rebooking call**. |
| Judges must be able to **dial a number or trigger an outbound call** themselves, during judging **2027-02-04 → 02-16**. | Always-on hosting with public WSS from day one, a funded Twilio balance through 02-16, and abuse limits on the outbound trigger (§7). |
| Demo video **< 3 min**, live call in the **first 10–15 s**. | The outbound "Call me" flow is the opening shot. |
| Public repo with an **open-source licence shown at the top** of the repo page. | `LICENSE` (MIT) at repo root. |
| New projects, or existing ones significantly changed after 2026-12-01. | Repo's first commit is after 12-01: fine. |
| Trial accounts can only call verified numbers and play a trial notice, so judges couldn't use them. A $25 promo code can be requested until 2027-01-22; **no fulfilment 2026-12-23 → 2027-01-04**; codes **expire 2027-01-25**. | Upgrade the Twilio account (about a $20 minimum first payment, which becomes usable balance) and request the promo code **before 12-23**. |

Submission period: 2026-12-01 → **2027-01-25 17:00 PT**. Winners announced 2027-02-19.

## 1. What we build

**"Travel desk that calls you first."** One voice agent for travel businesses, with three demo-able abilities:

1. **Proactive disruption call (outbound, headline).** A flight in the mock backend is cancelled → the agent phones the
   traveller, explains what happened, offers the two best rebooking options, takes interruptions and questions, and
   rebooks the chosen one after a spoken read-back and "yes".
2. **Trip hotline (inbound).** Call the number, verify with booking reference + last name, then: booking status,
   baggage and change-fee policy, change or cancel a booking, or ask for a person.
3. **Warm human handoff.** When the caller asks for a person (or BUSINESS.md rule 5 triggers), the call moves to a
   human number, and the human first hears a one-sentence summary (call whisper) before being connected.

Cross-cutting: **two demo tenants** (own persona and voice; tenant comes from the dialled number or the server-side
outbound job) and a **live ops console** showing the transcript, tool calls and per-turn latency during the call.
Stretch: **mid-call English ⇄ Spanish**.

Cut for cost: **SMS** (US A2P 10DLC registration costs money and takes weeks; the itinerary is read aloud and shown
on the console instead), **call recording** ($0.0025/min; transcripts come free from the agent's events), a second
phone number (optional at $1.15/month).

Out of scope (kept in the platform roadmap): LiveKit, web widget, real GDS connectors, Vault, Kubernetes, simulator
audio/phone modes, post-call AssemblyAI pipeline, analytics, RBAC/OIDC.

## 2. Cost choices

Prices found 2026-12-19 from Twilio and Deepgram pages and secondary sources. **Check them in each console before
relying on them.** Budget assumes about 600 call minutes in total (≈400 building and testing, ≈200 during judging).

### 2.1 Voice stack: options the rules allow

| Option | Cost per minute on top of Twilio voice minutes | ≈600 min | Notes |
|---|---|---|---|
| **Media Streams + Deepgram Voice Agent API** ✅ | Media Streams ≈ $0.004 (2019 list price, unconfirmed); Deepgram ≈ $0.075 **paid from the $200 free signup credit** (no card needed) | **≈ $2.40 to Twilio, $0 to Deepgram** (≈$45 of the credit) | STT (Nova-3/Flux), LLM (Deepgram-managed) and TTS (Aura-2) in one WebSocket, with barge-in events and function calling. Deepgram and Twilio publish inbound and outbound reference apps for exactly this setup. Deepgram is already an approved vendor. |
| Conversation Relay | $0.07 Twilio fee, plus an LLM we pay for | ≈ $42 + LLM | Recommended by the rules but about $42 more. Whether the fee includes STT/TTS isn't clear from what we found. Fallback if Deepgram's credit or terms change. |
| Agent Connect | ≈ $0.10 (alpha pricing doc) | ≈ $60 | Most expensive. |
| Elastic SIP + self-hosted LiveKit | SIP trunk minutes + our own STT/LLM/TTS + hosting a media server | small per minute, weeks of work | Platform plan; too slow to build for the deadline. |

Free LLM API tiers (Gemini, Groq) were checked and rejected: their current free limits (a few requests or a few
thousand tokens per minute) are too low for a live call, where every turn is one request carrying the whole prompt.

### 2.2 Everything else

| Component | Choice | Cost |
|---|---|---|
| Twilio account | Upgrade (≈$20 minimum first payment becomes balance) + $25 hackathon promo | $20 out of pocket, spent on usage |
| Phone number | 1 US local number | $1.15/month (≈$2.30 for Dec→Feb) |
| Voice minutes | US inbound ≈ $0.0085/min, outbound ≈ $0.014/min | ≈ $5–8 |
| Human handoff leg | Outbound dial to the handoff phone | < $1 |
| Speech, LLM, TTS | Deepgram Voice Agent API | $0 (from free credit) |
| Hosting | Google Cloud **e2-micro, Always Free** (1 VM in `us-east1`; the external IPv4 may bill ≈$3.65/month, H-042) | $0 to ≈$4. Free egress is about 1 GB/month; bridged audio is ≈1.4 MB/min, so ≈0.85 GB for 600 min; any overage costs cents |
| Alternative host | Oracle Cloud Always Free Arm VM (10 TB egress) | $0, but new instances often fail for lack of capacity |
| TLS + hostname | Caddy with automatic Let's Encrypt certificate on a free `sslip.io` hostname for the VM IP | $0 |
| Database | Postgres in Docker on the same VM | $0 |
| Local development tunnel | `cloudflared` quick tunnel (no account) | $0 |
| Video | OBS + YouTube | $0 |
| **Expected out of pocket** | | **≈ $20** (the Twilio upgrade payment). That payment plus the $25 promo is ≈ $45 of balance against ≈ $11–14 of expected Twilio usage, leaving room for retries and judging calls. A Google Cloud billing account needs a card but stays at $0 within the free tier. |

Spend guards: a Twilio usage trigger (alert at $15), the Deepgram usage page, a Google Cloud budget alert at $1, and
the outbound-call caps in §7.

## 3. How each judging criterion is earned

| Criterion | What earns it |
|---|---|
| **Technological Implementation** — Twilio use, real-time speech, interruptions, latency, non-trivial code, AI integration | Bidirectional Media Streams bridge; barge-in (Deepgram `UserStartedSpeaking` → Twilio `clear` flushes queued audio at once); function calling into a typed tool layer with idempotent writes and a server-enforced confirmation step; outbound calls and live call redirect via the Twilio REST API; signed webhook validation; per-turn latency measured and shown |
| **Design** — natural turn-taking, fitting voice, graceful errors | Per-tenant persona and Aura-2 voice; short spoken sentences; read-back before writes; recovery lines for tool errors, silence and unclear booking codes; DTMF fallback for booking references; warm handoff |
| **Potential Impact** | Flight disruption is the moment travellers hit jammed phone lines; the demo shows a complete rebooking |
| **Innovation/Idea** | The agent calls *you* first, rebooks end-to-end, and hands off warm with a whispered summary |

## 4. System shape

```mermaid
flowchart TB
  P[Traveller's phone] <-->|PSTN audio| N[Twilio phone number]
  J[Judge / demo browser]
  N -->|signed voice webhook| TW
  N <-->|"Media Streams WSS<br/>8 kHz mu-law audio, clear"| BR
  BR <-->|"WSS: audio + agent events<br/>function calls, barge-in"| DG[Deepgram Voice Agent API<br/>STT · managed LLM · TTS]

  subgraph gw["voice-gateway: one FastAPI service on a free e2-micro VM"]
    TW[TwiML webhooks<br/>inbound · outbound · whisper]
    BR[Media bridge<br/>+ per-tenant agent config]
    TL[Tool layer<br/>idempotency · confirmation guard]
    MB[Mock travel backend]
    EV[Event publisher<br/>fire-and-forget]
    UI[Ops console + Call-me page]
  end

  BR --> TL --> MB --> DB[(Postgres on the VM)]
  BR --> EV --> DB
  EV -->|SSE| UI
  J -->|Call me, rate limited| UI
  UI -->|create outbound call| API[Twilio REST API]
  TL -->|handoff: redirect call to Dial| API
```

One deployable service keeps the moving parts small enough for one person to build and keep alive through judging.
Module boundaries match the platform plan (tool layer ≈ Tool gateway, event publisher ≈ Event bus), so splitting
them out later is a move, not a rewrite.

## 5. Components

> Message and field names for Media Streams and the Deepgram Voice Agent API below are from memory and the vendors'
> reference apps; confirm them against current docs when building.

### 5.1 Twilio side

- **Phone number** — voice webhook → `POST /twiml/inbound`.
- **Media Streams (bidirectional)** — our TwiML:
  ```xml
  <Response>
    <Connect>
      <Stream url="wss://HOST/media">
        <Parameter name="conversation_id" value="…server-generated…" />
      </Stream>
    </Connect>
  </Response>
  ```
  Twilio sends `connected`, `start` (stream SID, call SID, custom parameters), `media` (base64 μ-law 8 kHz), `dtmf`,
  `mark`, `stop`. We send `media` (agent audio), `mark` (to know when playback finished) and `clear` (drop queued
  audio on barge-in).
- **REST API** — `calls.create` for the outbound disruption call (TwiML from `/twiml/outbound`); `calls(sid).update`
  with `<Dial>` TwiML for the human handoff, which ends the stream and bridges the human.

### 5.2 Deepgram Voice Agent API

One WebSocket per call. On open, the bridge sends a `Settings` message: audio in and out as μ-law 8 kHz (no
transcoding), listen = Nova-3 (or Flux), think = a Deepgram-managed LLM with the tenant's prompt and our function
definitions, speak = the tenant's Aura-2 voice, plus a greeting. Deepgram then streams agent audio and events:
`ConversationText` (transcript lines), `UserStartedSpeaking` (barge-in), `AgentThinking`, `FunctionCallRequest`,
`AgentStartedSpeaking`, `AgentAudioDone`. The bridge can send `FunctionCallResponse`, `InjectAgentMessage` (filler
lines) and `UpdateSpeak` (voice change, used for the Spanish stretch goal).

### 5.3 voice-gateway (`apps/voice-gateway`, Python 3.12, FastAPI, asyncio)

| Module | Responsibility |
|---|---|
| `twiml.py` | Validates `X-Twilio-Signature`. Resolves the **tenant from the dialled `To` number** (inbound) or from the server-side outbound job (outbound), never from anything the caller says (CONSTRAINTS #1). Creates the `conversations` row; returns the Stream TwiML. `/twiml/whisper` returns `<Say>` with the handoff summary for the human. |
| `bridge.py` | One task pair per call: Twilio→Deepgram audio, Deepgram→Twilio audio. Handles `UserStartedSpeaking` by sending Twilio `clear`; dispatches `FunctionCallRequest` to the tool layer without blocking audio; forwards `dtmf` digits as text context. Never awaits the DB or analytics on the audio path (CONSTRAINTS #5). |
| `agent_config.py` + `prompts/` | Builds the `Settings` payload per tenant and direction: persona, voice, greeting, the function list allowed in this call, voice rules (short sentences, one question at a time, spell codes with the phonetic alphabet). |
| `tools/` | `find_booking`, `get_flight_status`, `search_rebooking_options`, `get_fare_rules`, `prepare_change`, `commit_change`, `cancel_booking`, `lookup_policy`, `request_human`. **Confirmation guard:** `prepare_change` returns a spoken summary and a `confirmation_id`; `commit_change` accepts only a `confirmation_id` from this conversation and is idempotent on (`conversation_id`, action) (CONSTRAINTS #7). Fees come from fare rules, never from the LLM (BUSINESS rule 4). Before slow tools the bridge sends a filler line. |
| `travel/mock_backend.py` + `seed.json` | Mock airline/agency data per tenant: flights with status, bookings, passengers, fare rules, a short policy knowledge base. The console's "cancel flight" action starts the outbound flow. |
| `events.py` | `asyncio.Queue` → background writer to Postgres + in-process pub/sub → SSE. |
| `web/` | Server-rendered pages (Jinja + HTMX + SSE): **Call me** (enter phone number, pick tenant/scenario, rate limited), **Live console** (active calls, transcript, tool-call timeline, per-turn latency), **Conversation detail**, **Scenario admin**. Behind a shared password given to judges in the submission. |

### 5.4 Turn handling, barge-in and latency

```mermaid
sequenceDiagram
  autonumber
  participant C as Caller
  participant T as Twilio Media Streams
  participant B as bridge.py
  participant D as Deepgram Voice Agent
  participant K as tools + mock backend

  C->>T: speaks
  T->>B: media (mu-law frames)
  B->>D: audio frames
  D-->>B: FunctionCallRequest search_rebooking_options
  B->>D: InjectAgentMessage "One moment, checking flights."
  D-->>B: agent audio (filler)
  B-->>T: media
  B->>K: search_rebooking_options()
  K-->>B: 2 options
  B->>D: FunctionCallResponse
  loop agent speaks
    D-->>B: agent audio
    B-->>T: media
  end
  C->>T: barges in "the earlier one"
  T->>B: media
  B->>D: audio frames
  D-->>B: UserStartedSpeaking
  B-->>T: clear (drop queued audio now)
  D-->>B: ConversationText (user / assistant)
  B--)K: events to queue (not awaited)
```

Latency rules (target: agent audio starts ≤ ~1 s after the caller stops; measure, don't assume):

- No transcoding: μ-law 8 kHz end to end.
- Host the VM in a US-East region (close to Twilio's default US1 region and Deepgram's US endpoint).
- Filler line before any tool that may take > 300 ms; tools against the mock backend should take < 50 ms.
- Record end-of-user-speech → first agent audio frame per turn in `turns` and show it on the console.

### 5.5 Graceful failure (Design criterion)

| Situation | Behaviour |
|---|---|
| Caller interrupts | Deepgram detects speech → bridge sends Twilio `clear` → agent stops at once. |
| Booking reference misheard | Ask to spell it or key it on the keypad; read back with the phonetic alphabet. |
| Tool error or timeout | One apology and one retry; second failure → offer a human (BUSINESS rule 5). |
| Deepgram socket drops | Play a short apology via `<Say>` (call redirect) and offer a callback or human. |
| Silence | Re-prompt once, then close politely. |
| Card details offered | Refuse by voice; payments are out of scope for the demo (CONSTRAINTS #4). |

## 6. Data model (Postgres, RLS kept)

Tenant-owned tables carry `tenant_id` with an RLS policy (CONSTRAINTS #2), so the platform schema can grow from it.

| Table | Purpose |
|---|---|
| `tenants` | name, persona, voice, languages, handoff number |
| `phone_numbers` | E.164 → tenant (the trusted tenant lookup) |
| `conversations` | call SID, tenant, direction, caller number (hashed for display), outcome, start/end |
| `turns` | seq, role, text (from `ConversationText`), latency fields |
| `tool_calls` | name, args (PII-redacted), result summary, duration, idempotency key, status |
| `pending_confirmations` | confirmation_id, conversation, action, payload, expiry |
| `travel_flights`, `travel_bookings`, `travel_passengers`, `travel_fare_rules`, `travel_policies` | Mock backend data, seeded per tenant |
| `outreach_jobs` | disruption-call requests: booking, target number, status, rate-limit bookkeeping |

## 7. Hosting, operations and abuse limits

- **Run:** systemd services on a Google Cloud e2-micro Always Free VM (`us-east1`, H-042): `caddy` (TLS on
  `<ip>.sslip.io`), `voice-gateway`, `console`, `traveller`, `postgres` (tuned for 1 GB RAM, 2 GB swap). Local
  development: `uv run` + `cloudflared` quick tunnel; a script points the Twilio number's webhook at the tunnel URL.
- **Keep alive until 2027-02-16:** systemd `Restart=always`, a free uptime check (Google Cloud uptime check or a cron
  on the VM), a Twilio balance alert.
- **Outbound trigger abuse limits:** per-number and per-IP daily caps, a global concurrency cap (2 calls; also keeps the
  1 GB VM comfortable), Twilio Voice geographic permissions limited to likely judge countries, password on the
  console, maximum call length (10 min). Outbound calls cost money and can be abused for toll fraud.
- **Secrets:** Twilio auth token and Deepgram key in a `.env` on the VM (not in git). Nothing tenant-specific exists
  because the backend is a mock (CONSTRAINTS #3 holds trivially).

## 8. Repository layout (hackathon)

```
LICENSE                     MIT
README.md                   what it is, number to call, how to run, demo video link
apps/voice-gateway/
  app/main.py               FastAPI app, routes mounted
  app/twiml.py  app/bridge.py  app/agent_config.py  app/events.py  app/db.py  app/settings.py
  app/prompts/              per-tenant persona files
  app/tools/                one module per tool family
  app/travel/               mock_backend.py, seed.json
  app/web/                  templates/, static/
  tests/                    tool layer, confirmation guard, bridge (recorded message fixtures)
infra/                      Dockerfile, docker-compose.yml, Caddyfile, migrations/, deploy script
docs/                       this file, platform plan, decisions, diagrams
```

**Testing:** unit tests for tools, the confirmation guard and tenant resolution; bridge tests replay recorded Twilio
and Deepgram message sequences (no paid minutes). Because the LLM runs inside Deepgram, whole-conversation checks are
a short scripted checklist of real test calls before each demo or deploy; keep them short to save minutes.

## 9. Five-week plan (today 2026-12-19 → submit by 2027-01-24, one day of buffer)

> **Superseded 2026-12-22** by [DUAL-SUBMISSION-PLAN.md](DUAL-SUBMISSION-PLAN.md) §5–§6 (the Cosmicraft 30-hour build becomes the first vertical slice). Kept for history.

| Week | Goal | Done when |
|---|---|---|
| 1 · Dec 19–27 | Accounts + skeleton | Twilio upgraded, promo requested **before 12-23**, Deepgram key, Google Cloud VM up with Caddy; number answers and talks via the Media Streams ↔ Deepgram bridge (start from the vendors' reference app). |
| 2 · Dec 28–Jan 3 | Inbound hotline does real work | Verify → status → change booking with prepare/commit confirmation; barge-in `clear`; filler before tools; Postgres persistence. |
| 3 · Jan 4–10 | Headline features | Outbound disruption call from the console and Call-me page; warm handoff with whisper. |
| 4 · Jan 11–17 | Polish + proof | Live console with latency; second tenant persona/voice; failure paths from §5.5; tests in CI. |
| 5 · Jan 18–24 | Ship | Abuse limits, alerts, README, video (script first, live call in first 15 s), Devpost text and this write-up; submit 01-24. |

Cut order if behind: Spanish → second tenant → whisper (keep a plain transfer) → console latency view.
Never cut: outbound call, real booking change with read-back, barge-in.

## 10. Open questions for the owner

1. Approving **proactive disruption outreach** as a caller workflow changes BUSINESS.md intents; approve before it is
   recorded there. Verification on an outbound call: proposal is "confirm last name + booking reference before any
   detail", same as inbound.
2. Which phone should receive human handoffs during judging (it gets real calls from judges).
3. Confirm the expected Twilio balance alert threshold ($15 proposed).
