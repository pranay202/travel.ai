# travel.voice.ai

A travel platform you can phone. You call one number and **Dora**, the platform's AI agent, answers. She puts
together the best mix of flights, hotels and cars for what you need from the companies on the platform, reads the
whole trip back with one total, and books, changes or cancels each part once you say yes.

The companies on the platform (**tenants**) supply the services: in the demo, **Skyline Airways** (flights),
**Lumen Hotels** (Paris and Rome hotels) and **Roadway Rentals** (cars). They have no agent of their own. Each pays
the platform ₹999 a month plus ₹12 per call minute on calls that booked its services, and sees its own P&L and the
calls that mentioned it in the console; the platform sees everything.

> **Model change (2026-12-26):** the platform owns the number and the one agent, Dora; the suppliers have none.
> Design: [docs/specs/2026-12-26-dora-platform-console-design.md](docs/specs/2026-12-26-dora-platform-console-design.md);
> a recorded live run: [docs/E2E-RUN-2026-12-26-DORA.md](docs/E2E-RUN-2026-12-26-DORA.md). The diagrams in
> [docs/diagrams/](docs/diagrams/) were redrawn against the code on 2026-12-27.

This README explains in plain language how the system works: which part does what, how the AI "thinks", which
language model it uses and why, and how a phone call goes from a ringing phone to a booking in the database.

> **Status (2026-12-26):** the inbound phone call path with Dora, trip packages across three tenants, the tool
> gateway and supplier hop, and the platform console (Platform and Tenant workspaces, P&L, date range, paging) are
> built and tested, and so is the "Talk to Dora" web page, where a traveller signs in, speaks or types to the same
> agent without a phone, books, and sees their trips (423 tests in all). The booking reference is emailed after a web
> or phone booking. Outbound "your flight was cancelled" calls and warm hand-off to a human are designed but
> not wired up yet. See [What is built and what is not](#what-is-built-and-what-is-not).

---

## Contents

1. [The short version](#1-the-short-version)
2. [Who does what: the cast](#2-who-does-what-the-cast)
3. [The big picture](#3-the-big-picture)
4. [One phone call, start to finish](#4-one-phone-call-start-to-finish)
5. [How the agent thinks: ears, brain, mouth](#5-how-the-agent-thinks-ears-brain-mouth)
6. [Which AI models, and why these](#6-which-ai-models-and-why-these)
7. [The agent's tools](#7-the-agents-tools)
8. [Why the AI cannot do damage: the safety rails](#8-why-the-ai-cannot-do-damage-the-safety-rails)
9. [Many companies, one system](#9-many-companies-one-system)
10. [What is saved after a call, and the admin console](#10-what-is-saved-after-a-call-and-the-admin-console)
11. [Where things live in the code](#11-where-things-live-in-the-code)
12. [Run it](#12-run-it)
13. [What is built and what is not](#what-is-built-and-what-is-not)
14. [Glossary](#glossary)
15. [Further reading](#further-reading)

---

## 1. The short version

Think of a small call centre with four workers:

- **The switchboard (Twilio)** answers the phone and turns your voice into a stream of tiny audio packets.
- **The relay desk (our `voice-gateway`)** passes those packets back and forth between the switchboard and the
  agent, and makes sure only genuine calls get through.
- **The agent (Deepgram Voice Agent)** listens to you, thinks with a language model, and speaks back.
- **The back office (our `travel-core` tool gateway + mock suppliers + Postgres)** holds the real data: flights,
  bookings, prices and policies. The agent cannot touch that data directly. It has to ask the back office through a
  fixed set of forms ("tools"), and the back office checks every request.

After the call, a record of what happened (transcript, tools used, outcome, latency, cost) lands in the database,
and the **admin console** shows it to the travel company.

---

## 2. Who does what: the cast

| Role | What it is | What it does on a call | Where |
|---|---|---|---|
| **Caller** | A traveller on a phone | Speaks; hears the agent | — |
| **Twilio** | Phone company in the cloud (external service) | Owns the phone number, asks our server what to do with a call, then streams the call's audio to us over a WebSocket | external |
| **voice-gateway** | Our FastAPI web service | Checks the call is really from Twilio, works out which company was dialled, opens one audio **Bridge** per call | [`apps/voice-gateway`](apps/voice-gateway) |
| **Bridge** | One object per call | Pumps caller audio to Deepgram and agent audio back to Twilio; handles interruptions; ends the call | [`bridge.py`](apps/voice-gateway/src/voice_gateway/bridge.py) |
| **Deepgram Voice Agent** | Speech AI service (external) | Three jobs in one connection: speech-to-text, runs the language model, text-to-speech | external |
| **Language model (LLM)** | Claude Haiku 5.5, with GPT-5.4-mini as backup, hosted by Deepgram | Decides what to say next and which tool to use | external (inside Deepgram) |
| **VoiceAgentSession** | Our client for Deepgram | Sends the agent's instructions, forwards audio, answers tool requests, says "one moment" while a tool runs | [`session.py`](packages/travel-core/travel_core/voice/session.py) |
| **Tool gateway / Conversation** | Our rule-keeper, one Conversation per call | The only door from the AI to travel data. Validates every tool call, checks the caller is verified, holds quotes until the caller says yes, writes an audit row | [`gateway.py`](packages/travel-core/travel_core/tools/gateway.py) |
| **Mock suppliers** | A pretend airline, hotel chain and car rental firm on Postgres tables, each its own tenant | Search, quote prices and fees, make, change and cancel reservations | [`mock.py`](packages/travel-core/travel_core/travel/mock.py) |
| **Postgres** | The one database | Stores companies, flights, bookings, calls, transcripts, tool calls. Row-level security keeps each company's rows apart | [`migrations/`](packages/travel-core/travel_core/migrations) |
| **Admin console** | Web dashboard with a sign-in per user | Shows the platform calls, transcripts, KPIs, P&L, bookings, customers and Dora's setup; each supplier sees only its own workspace | [`apps/console`](apps/console) |
| **travel-core CLI** | Command-line tool | Creates the tables, loads demo data, cancels a flight for a demo, lets you type to the agent | [`cli.py`](packages/travel-core/travel_core/cli.py) |

---

## 3. The big picture

```mermaid
flowchart TB
    caller(["📞 Phone caller"])
    web(["💻 Web traveller<br/>(signed in by emailed code)"])

    subgraph twilio["Twilio (cloud)"]
        num["Phone number"]
        ms["Media Streams<br/>(live audio)"]
    end

    subgraph gw["voice-gateway (our server)"]
        hook["Webhook<br/>POST /twiml/inbound"]
        bridge["Bridge<br/>(one per call)"]
    end

    subgraph tw["traveller web page (our server)"]
        talk["Talk<br/>WS /talk, speech or text"]
    end

    subgraph dg["Deepgram Voice Agent (cloud)"]
        ears["👂 Listen<br/>Flux speech-to-text"]
        brain["🧠 Think<br/>LLM: Claude Haiku 5.5<br/>backup: GPT-5.4-mini"]
        mouth["🗣️ Speak<br/>Aura-2 voice"]
    end

    subgraph core["travel-core (our library)"]
        session["VoiceAgentSession"]
        tools["Tool gateway<br/>(rules + audit)"]
        hop["Supplier hop<br/>(grant check)"]
        suppliers["Mock flights, hotels, cars<br/>(supplier tenants)"]
        courier["Courier<br/>(outbox sender)"]
    end

    db[("Postgres<br/>one database,<br/>rows split by company")]
    console["Admin console<br/>(sign-in per user)"]
    mail["Gmail SMTP ·<br/>Telegram"]

    caller <--> num
    num -->|"step 1: call arrives"| hook
    hook -->|"step 2: stream the audio to /media"| ms
    ms <-->|"step 3: audio both ways"| bridge
    web <-->|"audio or text"| talk
    bridge <--> session
    talk <--> session
    session <-->|"audio + events"| ears
    ears --> brain --> mouth
    brain -->|"tool request"| session
    session --> tools --> hop --> suppliers --> db
    tools -->|"call record, audit, outbox"| db
    db --> courier --> mail
    db --> console
```

```

Two things to notice:

- **The audio never stops for the database.** Audio flows Twilio ⇄ Bridge ⇄ Deepgram (or browser ⇄ Talk ⇄
  Deepgram) on its own path. Tool calls
  and record-keeping run as separate background tasks, so a slow database query can't make the caller hear silence
  or stutter.
- **The AI never talks to the database.** The LLM can only *ask* for a tool. Our code decides whether to run it.

---

## 4. One phone call, start to finish

### 4a. Setting up the call

```mermaid
sequenceDiagram
    autonumber
    actor C as Caller
    participant T as Twilio
    participant W as voice-gateway<br/>/twiml/inbound
    participant DB as Postgres
    participant B as Bridge<br/>/media
    participant D as Deepgram

    C->>T: dials Skyline's number
    T->>W: POST /twiml/inbound (From, To, signature)
    W->>W: check X-Twilio-Signature (else 403)
    W->>W: kill switch on? line full? → polite "sorry" and hang up
    W->>DB: which company owns the dialled number "To"?
    DB-->>W: tenant = skyline
    W-->>T: TwiML: "open a stream to wss://…/media"<br/>+ conversation_id, tenant_id, signed token, masked caller
    T->>B: opens WebSocket, sends "start" with those parameters
    B->>B: verify token (HMAC, 2-minute expiry)
    B->>DB: insert live call row (conversations)
    B->>D: connect, send Settings (prompt, tools, voice, greeting)
    D-->>B: SettingsApplied
    D-->>C: "Hi, I'm Dora, your travel assistant. How can I help with your trip?"
```

What each step protects:

- **Signature check (step 3):** only Twilio can call the webhook. A stranger posting fake data gets a 403.
- **Tenant from the dialled number (steps 5–6):** the company is decided by *which number was called*, never by
  anything the caller says. Saying "I'm calling Skyline" changes nothing: the platform number is the platform.
- **Signed token (steps 7–9):** the `/media` WebSocket is public. The webhook signs `(conversation_id, tenant_id)`
  with a secret, and the Bridge refuses any stream whose token doesn't match or is older than two minutes. So nobody
  can open a stream and claim to be another company. ([`stream_auth.py`](apps/voice-gateway/src/voice_gateway/stream_auth.py))
- **Kill switch and caps:** `CALLS_ENABLED=false` closes the line in seconds. At most 2 calls at once and 5 minutes per
  call by default, to guard credit and stop abuse. ([`config.py`](apps/voice-gateway/src/voice_gateway/config.py))

### 4b. During the call

Two loops run side by side inside the Bridge:

```mermaid
flowchart TB
    subgraph inLoop["Loop 1 · caller → agent"]
        direction LR
        t1["Twilio 'media' message<br/>(base64, 20 ms of phone audio)"] --> d1["decode"] --> s1["session.send_audio()"] --> dg1["Deepgram"]
    end
    subgraph outLoop["Loop 2 · agent → caller"]
        direction LR
        dg2["Deepgram audio bytes"] --> p1["Bridge._play()"] --> e1["encode base64"] --> t2["Twilio 'media' message"]
    end
    inLoop ~~~ outLoop
```

The audio is **8 kHz μ-law**, the format phone networks use. It goes through untouched in both directions: no
converting, no resampling, no added delay.

**Interruptions (barge-in).** When the caller starts talking over the agent, Deepgram sends `UserStartedSpeaking`.
The Bridge tells Twilio `clear`, which throws away any agent audio still queued. The agent stops mid-sentence, as
a person would.

### 4c. Ending the call

The call ends when the first of these happens: the caller hangs up, Deepgram drops, or the time cap is reached.
Then the Bridge closes the Deepgram connection. If a booking was in the middle of being written, it is allowed to
finish (a booking half-made is worse than one finished). Finally `Conversation.close()` writes the call record. If
the speech service failed, Twilio plays *"Sorry, this call has to end now. Please call again if you need more
help."* instead of leaving dead air.

---

## 5. How the agent thinks: ears, brain, mouth

All three run inside **one WebSocket connection to Deepgram's Voice Agent API**. We send audio in and get audio
back. In between, Deepgram does this on every turn:

```mermaid
flowchart TB
    audio["Caller's voice<br/>(μ-law 8 kHz)"] --> listen
    listen["👂 LISTEN · Deepgram Flux<br/>turns speech into text<br/>and spots when the caller<br/>has finished their turn"]
    listen --> think
    think{"🧠 THINK · LLM<br/>reads: rules + persona +<br/>conversation so far +<br/>list of 22 tools"}
    think -->|"just answer"| speak
    think -->|"needs data"| fc["FunctionCallRequest<br/>e.g. find_booking(...)"]
    fc --> ours["Our code runs the tool<br/>(tool gateway → mock suppliers)"]
    ours -->|"FunctionCallResponse (JSON result)"| think
    speak["🗣️ SPEAK · Deepgram Aura-2<br/>turns the reply into a voice<br/>(Dora = thalia)"]
    speak --> out["Agent's voice back<br/>to the caller"]
```

### What the language model is told

At the start of each call our code sends a **Settings** message ([`settings.py`](packages/travel-core/travel_core/voice/settings.py)).
It contains:

1. **Who it is.** "You are Dora, the travel assistant of travel.voice.ai, a travel platform…", plus the persona
   ("warm, calm and resourceful…").
2. **How to talk on a phone.** Short sentences, one question at a time, no lists or symbols, say times and amounts the
   way people do, spell booking references with the phonetic alphabet (Bravo, Romeo, Victor…).
3. **Rules it must never break.** Verify the caller before discussing a booking. Only state prices and policies a
   tool returned *in this call*. Before booking, changing or cancelling: prepare, read it back, get a clear yes, then
   commit. Never take card numbers. Offer a person if the caller is upset or asks twice.
4. **The tools** it may use, each with a description and the exact fields it needs (generated from Python classes,
   see [§7](#7-the-agents-tools)).
5. **The greeting** to speak first, and **key terms** that help the speech-to-text recognise names like
   "travel.voice.ai" and "Dora" and words like "rebook" and "Flex".

### Little things that make it feel natural

| Behaviour | How it works | Code |
|---|---|---|
| **"One moment, let me check that."** | If a tool takes longer than 0.3 s, our code asks Deepgram to say this filler line so the caller isn't left in silence. If the tool is faster, nothing is said. | `session.py` `_say_filler` |
| **Waits for you to finish** | Deepgram can send a tool request *before* you've stopped talking (to save time). For tools that matter (prepare, commit, hand-off) we set `defer_until_eot` so it waits for your end of turn. | `definitions.py` |
| **Changing your mind mid-request** | If you speak again, Deepgram may cancel a tool request. Lookups are simply stopped. A booking already being written is allowed to finish, and the model is told "this is already done" so it never believes a finished booking didn't happen. | `session.py` `_void_call` |
| **Keeps the line open** | When no audio has been sent for 8 s, our code sends a KeepAlive so Deepgram doesn't close the connection. | `session.py` `_keep_alive` |
| **Tool errors become instructions** | A failed tool never crashes the call. It returns `{"error": ..., "instruction": "Apologise once and try again."}`. After two failures in a row: "offer to transfer the caller to a person". | `gateway.py` `call` |

---

## 6. Which AI models, and why these

| Job | Model | Set in |
|---|---|---|
| Speech-to-text (ears) | **Deepgram Flux** (`flux-general-en`) | `VoiceConfig.listen_model` |
| Language model (brain) | **Claude Haiku 5.5** (`claude-haiku-5-5`, by Anthropic), with **GPT-5.4-mini** (by OpenAI) as the backup, both run by Deepgram | `VoiceConfig.think_models` |
| Text-to-speech (mouth) | **Deepgram Aura-2**, voice set on the agent's account: `aura-2-thalia-en` (Dora) | `tenants.voice` in the database |

### Why a *small, fast* language model

On a phone call, the thing people notice most is **the pause before the agent answers**. Most of that pause is the
language model producing its first words. A small model like Claude Haiku starts answering much sooner than a large
one, and it still handles **tool use** well (choosing a tool and filling in its fields correctly), which this agent
needs for every real task. The rules in the prompt and the checks in our code carry the safety, so the model doesn't
have to be the largest one available. (Decision H-003 in [DECISIONS.md](docs/DECISIONS.md).)

### Why the model runs *inside Deepgram* rather than called directly

Decision H-007 ("cheapest or free option the hackathon allows"):

- **One connection does everything.** Deepgram's Voice Agent API bundles listening, thinking and speaking. We don't
  have to stitch three services together or manage turn-taking ourselves.
- **Cost.** Deepgram's bundle is about **$0.075 per minute**, paid from the free sign-up credit, so the AI side costs
  nothing during the hackathon. Both chosen models are on Deepgram's standard price tier. Alternatives such as
  Twilio Conversation Relay plus a separate LLM bill, or Twilio Agent Connect, cost more per minute. Free tiers of
  other LLM APIs are too rate-limited for live calls.
- **A backup brain.** The `think` setting is a list. Deepgram tries Claude Haiku 5.5 first and falls back to
  GPT-5.4-mini if the first provider fails, so one provider's outage doesn't kill the call.

**Trade-off accepted:** because the model runs inside Deepgram, whole-conversation testing needs real calls or the
`travel-core chat` command. And transcripts, verified details and prompts pass through Deepgram and its model
providers, so check Deepgram's data opt-out before using real travellers' data.

### Why Flux and Aura

- **Flux** is Deepgram's speech-to-text model built for conversations: besides the words, it detects when the caller
  has finished their turn, which is what lets the agent reply quickly without cutting people off.
- **Aura-2** voices are Deepgram's own, so speaking stays in the same connection with no extra vendor. Each company
  picks its voice in the database.

### Estimated cost of one minute of call

| Part | USD / minute (estimate) |
|---|---|
| Twilio inbound call leg | 0.0085 |
| Twilio Media Streams | 0.004 |
| Deepgram Voice Agent (ears + brain + mouth) | 0.075 |
| **Total** | **≈ 0.0875** |

These are unconfirmed list prices ([`calls.py`](packages/travel-core/travel_core/calls.py)); the console labels cost
"est.".

---

## 7. The agent's tools

The language model can't read the database. It can only call these 22 tools. Each tool's fields are defined once as
a Python (pydantic) class in [`definitions.py`](packages/travel-core/travel_core/tools/definitions.py). The same class
produces the JSON description sent to the model *and* validates whatever the model sends back. Anything malformed is
rejected with an explanation the model can act on.

| Tool | Kind | What it does |
|---|---|---|
| `find_booking` | look-up | Verifies the caller (booking reference + full name of a passenger) and loads their booking. Needed before any other booking tool. |
| `search_flights` | look-up | Finds bookable flights between two places, with price per fare class. |
| `get_flight_status` | look-up | On time, delayed or cancelled. |
| `search_rebooking_options` | look-up | Best alternative flights for the verified booking. |
| `get_fare_rules` | look-up | Change fees, refund rules, baggage for the verified booking. |
| `lookup_policy` | look-up | Company policy: baggage, check-in, pets, children, disruption… |
| `prepare_booking` | prepare | Builds a quote for a new booking. Books nothing. |
| `commit_booking` | **write** | Makes the booking after the caller said yes. Returns the new reference. |
| `prepare_change` | prepare | Quotes moving the booking to another flight. Changes nothing. |
| `commit_change` | **write** | Makes the change after the yes. |
| `prepare_cancellation` | prepare | Quotes the refund. Cancels nothing. |
| `cancel_booking` | **write** | Cancels after the yes. |
| `request_human` | **write** | Transfer to a person (hand-off not wired to a phone line yet). |

### What happens when the model calls a tool

```mermaid
sequenceDiagram
    participant D as Deepgram (LLM)
    participant S as VoiceAgentSession
    participant G as Conversation<br/>(tool gateway)
    participant A as Mock supplier<br/>(via the hop)
    participant DB as Postgres

    D->>S: FunctionCallRequest: search_flights {origin: "Delhi", destination: "Bengaluru"}
    S->>S: start a 0.3 s timer for the filler line
    S->>G: call("search_flights", args)
    G->>G: validate args with the pydantic class
    G->>A: search_flights(tenant, ...) (5 s time limit)
    A->>DB: SELECT … (only this company's rows)
    DB-->>A: flights
    A-->>G: 3 best flights
    G->>G: remember these flight ids as "offered on this call"
    G-->>S: {"flights": [...]}
    S-->>D: FunctionCallResponse
    G-)DB: audit row in tool_calls (background, after the reply)
    D->>D: LLM turns the result into a spoken answer
```

---

## 8. Why the AI cannot do damage: the safety rails

Language models can misunderstand, make things up, or be talked into things. So the important rules are enforced
**by our code, not by asking the model nicely**. The `Conversation` object holds what the model must not be trusted
with: which company this is, which booking the caller proved is theirs, which flights were offered, and whether the
caller said yes.

### Rail 1: prove who you are first

Only `find_booking` accepts a booking reference, and it needs the **first and last name of a passenger on that
booking** too. Every other booking tool works on "the booking this caller verified", so there's no field where the
model could type someone else's reference. After two failed attempts, verification locks and the agent offers a
person. The error deliberately doesn't say which part was wrong.

Spoken references are cleaned up first: "B R V four K two", "bravo romeo victor 4 kilo 2" and "brv-4k2" all become
`BRV4K2`. Names are compared ignoring case, accents and spaces. ([`text.py`](packages/travel-core/travel_core/tools/text.py))

### Rail 2: no change without a clear "yes"

Every write is split into **prepare** and **commit**:

```mermaid
stateDiagram-v2
    [*] --> Quoted: prepare tool saves the quote (valid 10 min)
    Quoted --> ReadBack: agent reads details and price back
    ReadBack --> Agreed: caller's latest words are a plain yes
    ReadBack --> ReadBack: hedged answer such as yes but the later one
    Agreed --> Done: commit tool re-checks price and seats, writes once
    Quoted --> Superseded: a newer prepare replaces it
    Quoted --> Expired: 10 minutes pass
    Superseded --> [*]
    Expired --> [*]
    Done --> [*]
```

- The order matters: **quote → agent speaks → caller says yes.** The words that *asked* for the change ("yes, the
  later one") may reach us just after the quote is ready; requiring the agent to speak first stops those counting as
  agreement to a price the caller hasn't heard.
- "Yes" means yes, yeah, sure, correct, confirm, go ahead… with **no** hedge word (no, not, wait, actually, but,
  maybe, which…). The *latest* words win, so "yes… no, wait" is a no.
- At commit, the mock supplier refuses if the price, seats or booking changed since the quote. **The caller pays what
  was read out.**
- **Writes happen once.** The confirmation id is the idempotency key, so a retry after a timeout returns the first
  result instead of booking twice.
- New booking references are made by the system (6 characters, no 0/O/1/I), never invented by the model. Only flights
  that `search_flights` returned *on this call* can be booked.

### Rail 3: no card numbers, and redaction everywhere

The agent is told never to take card or bank details. Payment would go by a payment link. Before anything is stored,
transcripts, tool arguments and hand-off notes pass through `redact()`, which removes email addresses and any run of
8 or more digits, typed or spoken as words ("four five six…"). Eight is the cut-off: shorter than any phone or card
number, longer than times, prices and flight numbers. Caller phone numbers are shown masked: only the first three
characters and the last five digits are kept (`+15550100000` → `+15 ••••• 00000`).

### Rail 4: one company can never see another's data

See [§9](#9-many-companies-one-system).

---

## 9. Many companies, one system

```mermaid
flowchart LR
    n1["📞 the platform number"] --> r["resolve_tenant()<br/>the only lookup allowed<br/>before a company is known"]
    w["💻 web page"] --> pt["platform_tenant()"]
    r --> t1["tenant = platform<br/>Dora · thalia voice · INR"]
    pt --> t1
    t1 --> tx["tenant_tx(platform)<br/>SET ROLE travel_app<br/>app.tenant_id = …"]
    t1 --> hop["Supplier hop<br/>both sides must grant<br/>the pair + item kind"]
    hop --> sx["tenant_tx(skyline / lumen / roadway)<br/>audit row: supplier_calls"]
    tx --> rls[("Postgres row-level security:<br/>every tenant table has tenant_id,<br/>every query sees only<br/>one company's rows")]
    sx --> rls
```

- One platform account (travel.voice.ai) owns the phone number, the one agent **Dora**, the calls, customers and
  trips. Skyline Airways, Lumen Hotels and Roadway Rentals are **suppliers**: they hold their own flights, rooms, cars
  and reservations, and have no agent.
- The company is decided **only** from the dialled number on a signature-checked Twilio request (the web page is
  always the platform), never from caller input.
- Every database query goes through `tenant_tx()` ([`db.py`](packages/travel-core/travel_core/db.py)). It switches to
  a restricted database role and sets the current company. Postgres **row-level security** then hides every other
  company's rows. The supplier hop ([`suppliers.py`](packages/travel-core/travel_core/tools/suppliers.py)) is the only
  code that opens a supplier's transaction during a call, and only when both sides granted it.
- The admin console follows the same rule: each read is one tenant's transaction; the Platform pages read the
  platform and each supplier in turn and leave an audit row (`platform_reads`) in each supplier they read.
- Logins (console users and web travellers) live under their own database roles; the role the agent's code uses
  cannot read them.

---

## 10. What is saved after a call, and the admin console

While the call runs, a `CallRecord` collects everything in memory (cheap, no database work on the audio path). At
hang-up it becomes rows in the database:

```mermaid
erDiagram
    tenants ||--o{ tenant_numbers : "owns"
    tenants ||--o{ conversations : "receives"
    conversations ||--o{ call_turns : "transcript"
    conversations ||--o{ tool_calls : "audit"
    conversations ||--o{ pending_confirmations : "quotes"
    conversations }o--o| travel_customers : "caller"
    travel_customers ||--o{ travel_trips : "books"
    travel_trips ||--o{ travel_trip_items : "flight / stay / car"
    travel_trips ||--o{ travel_trip_travellers : "who travels"
    travel_customers ||--o{ traveller_contacts : "verified email / Telegram"
    traveller_contacts ||--o{ traveller_messages : "outbox"
    conversations ||--o{ partner_calls : "supplier's copy (in its tenant)"
    travel_customers |o--o| traveller_accounts : "web sign-in"
```

The full model, with every column, is [docs/diagrams/06-erd.html](docs/diagrams/06-erd.html).

```

| What | Where | Example |
|---|---|---|
| Who called, when, which direction | `conversations` | masked number, inbound/browser, start and end time |
| What the call was about | `conversations.intent` | status, policy, new booking, change, cancel (worked out from the tools used) |
| How it ended | `conversations.outcome` | booked, changed, cancelled, transferred, answered, abandoned, failed |
| How fast the agent replied | `latency_p50_ms`, `latency_p95_ms` | typical and worst-case reply delay |
| Interruptions | `barge_ins` | how often the caller talked over the agent |
| Estimated cost | `cost_usd` | minutes × $0.0875 |
| Redacted transcript | `call_turns` | each turn with its time offset |
| Every tool used | `tool_calls` | name, redacted args, status, duration |

The **admin console** ([`apps/console`](apps/console), `http://127.0.0.1:8765/admin/`) is a plain JavaScript page over
an API ([`admin_api.py`](apps/console/src/travel_console/admin_api.py)) that only reads travel data; its one setting
is the excerpt switch below. Its pages:

| Page | Shows |
|---|---|
| **Overview** | platform income, cost, profit and margin; charts per day |
| **Calls** | every call (phone or web), live ones marked; a side drawer with the transcript, tool timeline, per-supplier panel, web account and email status |
| **Tenants** | each supplier's plan fee, billed minutes, income and profit; a row opens that supplier's workspace |
| **Bookings / Customers** | every trip with each item's supplier and confirmation and whether it was emailed; customers with calls, trips and web account |
| **Dora** | agent name, voice, speech model, LLM chain and greeting (read from the same code the gateway runs, not a copy); tool usage and errors; reply-delay histogram; intent × outcome; interruptions |
| **Write actions** | every quote the agent read back (prepare) and what became of it (committed, superseded, expired) |
| **System health** | whether the voice-gateway is up, its call caps, row counts per tenant |
| **Sharing** | the per-supplier call-excerpt switch (below) |
| **Tenant workspace** | one supplier as it sees itself: its money, its calls (`partner_calls`), its reservations, its flights |

### Signing in to the console

Everyone signs in with their own email and password; there is no shared console password. Two roles:

| Role | Sees |
|---|---|
| **Platform admin** | every page of the Platform workspace, every tenant's workspace (each read is logged in that tenant's audit trail), and **System → Sharing** |
| **Tenant user** | only its own tenant's workspace: its money, its reservations and the calls that touched it. Any other tenant's link answers "not found" |

Create logins from the command line (the password is asked for without echo, at least 12 characters):

```bash
uv run travel-core console-user add --email you@example.com --role platform_admin --tenant platform
```

```bash
uv run travel-core console-user add --email staff@lumen.example --role tenant_user --tenant lumen
```

`console-user list`, `disable`, `enable` and `password` manage them; disabling a user or changing a password ends their
open sessions at once. Five wrong passwords lock an account for 15 minutes. The session lives in an `HttpOnly`,
`SameSite=Strict` cookie; set `CONSOLE_SECURE_COOKIES=1` behind https.

**Sharing call excerpts with a tenant** is off by default. A platform admin can turn it on per tenant under System →
Sharing; that tenant then sees, on each new call that touched it, a few redacted lines around Dora's requests to its
service. Turning it off deletes every excerpt already shared.

**Travellers get their own details.** On a call Dora can take an email and a Telegram number, spell them back and get
a yes. The first email holds only a 6-character code; once the caller reads it back to Dora, the trip summary and the
transcripts of later calls go to that address, and a one-time link connects Telegram. Set `SMTP_*`,
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` and, while testing, `DELIVERY_ALLOWLIST` in `.env` (see `.env.example`).

---

## 11. Where things live in the code

```text
travel.voice.ai/
├── apps/
│   ├── voice-gateway/              Twilio edge (FastAPI, port 8010)
│   │   └── src/voice_gateway/
│   │       ├── main.py             app setup: DB pool, tool gateway, /health, /media WebSocket
│   │       ├── twiml.py            /twiml/inbound: signature check, tenant lookup, Stream TwiML
│   │       ├── stream_auth.py      HMAC token that binds a stream to its call and company
│   │       ├── bridge.py           one call: Twilio audio ⇄ Deepgram session, barge-in, time cap
│   │       └── config.py           kill switch, call caps, keys (from the root .env)
│   ├── console/                    admin console (FastAPI, port 8765)
│   │   └── src/travel_console/
│   │       ├── server.py           serves /admin/ and its static files
│   │       ├── auth.py             sign-in, sessions, platform_admin / tenant_user checks, CSRF
│   │       ├── admin_api.py        shared API pieces: period, pager, one-tenant reader
│   │       ├── platform_api.py     /admin/api/platform/* (every tenant, merged; audited)
│   │       ├── tenant_api.py       /admin/api/tenant/{id}/* (one supplier)
│   │       ├── money.py            P&L rules in SQL
│   │       └── admin_static/       the browser UI (vanilla JS, charts, views)
│   └── traveller/                  "Talk to Dora" web page for travellers (FastAPI, port 8020, no Twilio)
│       └── src/traveller_web/
│           ├── main.py             the page, /talk WebSocket, origin check, caps, email courier
│           ├── account.py          sign-in by email code, the traveller's own trips
│           ├── talk.py             one conversation: browser audio or text ⇄ Deepgram session
│           ├── cards.py            tool results → the cards the page shows
│           └── static/             the page (vanilla JS, microphone and playback)
├── packages/
│   └── travel-core/                the shared core all three apps use
│       └── travel_core/
│           ├── voice/session.py    the Deepgram Voice Agent connection
│           ├── voice/settings.py   prompt, rules, models, voice, greeting
│           ├── tools/definitions.py  the 22 tools and their fields
│           ├── tools/gateway.py    the rule-keeper: verification, prepare/commit, audit, call record
│           ├── tools/trip_tools.py  search / prepare / commit a trip of flights, stays and cars
│           ├── tools/suppliers.py  the supplier hop: grant checks, audit, partner_calls at hang-up
│           ├── tools/text.py       spoken-reference parsing, yes-detection, redaction
│           ├── travel/backend.py   the contract any airline system must meet
│           ├── travel/mock.py      the mock suppliers on Postgres (flights, hotels, cars)
│           ├── travel/trips.py     the platform's trips (TripStore)
│           ├── travel/seed.json    demo companies, flights, bookings, policies
│           ├── calls.py            the call record: intent, outcome, latency, cost
│           ├── billing.py          plan fee, per-minute charge, USD→INR
│           ├── access.py           console passwords, lockout, sessions
│           ├── travellers.py       web sign-in codes, accounts, sessions
│           ├── delivery/           traveller contacts, the outbox, the courier (SMTP + Telegram)
│           ├── db.py               connection pool, tenant_tx (row-level security), migrations
│           ├── migrations/*.sql    the one database schema
│           ├── demo_history.py     60 days of fake calls for the console
│           └── cli.py              migrate / seed / console-user / courier / cancel-flight / chat
├── docs/                           plans, decisions, flows, constraints, diagrams, test scenarios
├── infra/                          the GCP VM: bootstrap, deploy, Caddyfile, systemd units, backups
├── postman/                        request collection for the gateway endpoints
└── pyproject.toml                  uv workspace: one lockfile, one virtualenv
```

Why the split: **travel-core** holds everything about *travel and the agent* and has no idea about phones. The
**voice-gateway** knows about Twilio and nothing about airlines. That's why the same agent also works from a
keyboard (`travel-core chat`), and why another phone provider or a real airline system could be plugged in later by
replacing one side.

Inside travel-core the same idea repeats: the tool gateway only knows the `TravelBackend` *contract*
([`backend.py`](packages/travel-core/travel_core/travel/backend.py): "search flights", "quote a change", "execute
this quote with this idempotency key"…). The voice-gateway's and the traveller page's `main.py` are what plug the mock suppliers into it. A real
booking system (a GDS) would be a second implementation of that contract, with no change to the tools or the rules.

Who imports whom (from the knowledge graph):

```mermaid
flowchart LR
    main["voice-gateway main.py"] --> twiml["twiml.py"] & bridge["bridge.py"]
    main --> mock
    bridge --> session["voice/session.py"] & settings["voice/settings.py"]
    session --> gateway["tools/gateway.py"]
    gateway --> backend["travel/backend.py<br/>(contract)"]
    mock["travel/mock.py"] -.->|implements| backend
    gateway --> calls["calls.py"] & db["db.py"]
    mock --> db
    console["console platform_api.py / tenant_api.py"] --> db & settings
    traveller["traveller main.py"] --> talk["talk.py"]
    talk --> session
    traveller --> mock
    gateway --> hop["tools/suppliers.py"] --> mock
    gateway --> delivery["delivery/store.py"] --> db
```

---

## 12. Run it

Needs Python 3.12, [uv](https://docs.astral.sh/uv/) and Postgres 14 or newer. Run everything from the repository root.
There is one `.env` for the whole repository.

```bash
uv sync
```
```bash
cp .env.example .env
```

Fill in `DATABASE_URL`, `DEEPGRAM_API_KEY`, and for phone calls `TWILIO_AUTH_TOKEN` and `PUBLIC_HOST`. Then:

```bash
createdb travel_voice
```
```bash
uv run travel-core migrate
```
```bash
uv run travel-core seed --history
```

**Type to the agent** (no phone needed; uses Deepgram credit):

```bash
uv run travel-core chat skyline
```

Try booking reference `BRV4K2` with the name Ananya Sharma, or ask for "a flight from Delhi to Bengaluru".

**Take real phone calls:**

```bash
uv run voice-gateway
```

Expose port 8010 publicly (for example with `cloudflared tunnel --url http://localhost:8010`), put that host in
`PUBLIC_HOST`, and set the Twilio number's Voice webhook to `https://<host>/twiml/inbound`. Phone test scripts are in
[docs/E2E-VOICE-SCENARIOS.md](docs/E2E-VOICE-SCENARIOS.md).

**Talk to Dora in a browser** (speak or type; no phone or Twilio account needed; uses Deepgram credit):

```bash
uv run traveller
```

Then visit `http://127.0.0.1:8020/` and sign in with a code sent to your email (the `SMTP_*` settings are needed; while
`DELIVERY_ALLOWLIST` is set, only those addresses can sign in). It runs beside the phone line, not instead of it. Limits and the kill switch are
the `WEB_*` settings in `.env.example`; details in [apps/traveller/README.md](apps/traveller/README.md).

**Open the admin console:**

```bash
uv run console
```

Then visit `http://127.0.0.1:8765/admin/`.

**Run the tests** (they start a throwaway Postgres, so `initdb` must be on `PATH`):

```bash
uv run pytest -q
```

---

## What is built and what is not

| Feature | State |
|---|---|
| Inbound phone call: webhook, signed stream, audio bridge, barge-in, caps | ✅ built, tested with a fake Deepgram; a real call on the new bridge is not yet verified |
| Deepgram session: prompt, tools, filler, cancelled tool calls, keep-alive | ✅ built |
| Tool gateway: verification, prepare/commit consent, idempotent writes, redaction, audit | ✅ built |
| Mock suppliers (flights, hotels, cars), the platform account, seed data | ✅ built |
| Call records and admin console | ✅ built |
| Type-to-the-agent CLI (`travel-core chat`) | ✅ built |
| Outbound "your flight was cancelled" call | 🟡 prompt and `cancel-flight` command exist; placing the Twilio call is not built |
| Warm hand-off to a human | 🟡 `request_human` tool exists; the phone transfer is not wired, so on a real call the agent apologises that nobody is available |
| "Talk to Dora" web page (`apps/traveller`): sign-in by email code, speech or text, live transcript, cards, own trips | ✅ built; sign-up, booking and cancelling by typing, and a spoken question, checked live with Deepgram |
| Booking reference by email, from the web page or a call | ✅ built; checked live with a stand-in mail server and typed turns on the phone prompt, not yet on a real phone call |
| Browser call through Twilio (Voice JS SDK) | 🟡 the gateway recognises browser calls; the token endpoint and page are not built (the web page above does not need them) |
| Language switching | ⬜ planned stretch goal |

Known limits: one flight per booking, one-way, all passengers move together; the yes-check understands English plus
"sí".

---

## Glossary

| Term | Meaning |
|---|---|
| **STT / speech-to-text** | Turning spoken audio into written words. |
| **TTS / text-to-speech** | Turning written words into a spoken voice. |
| **LLM** | Large language model: the AI that reads the conversation and decides what to say or which tool to use. |
| **Tool / function call** | A structured request from the LLM, such as `find_booking(reference, first_name, last_name)`, that our code runs and answers. |
| **Tenant** | One travel company using the system. |
| **TwiML** | Twilio's small XML language. Our webhook replies with TwiML that says "stream this call's audio to our server". |
| **Media Streams** | Twilio feature that sends a call's live audio over a WebSocket. |
| **WebSocket** | A connection that stays open so both sides can send messages at any time; used for live audio. |
| **μ-law, 8 kHz** | The compressed audio format telephone networks use. |
| **Barge-in** | The caller interrupting the agent; the agent stops talking. |
| **End of turn** | The moment the caller has finished speaking and expects a reply. |
| **Latency p50 / p95** | Typical reply delay / reply delay that 95% of turns beat. |
| **Row-level security (RLS)** | A Postgres feature that filters rows per company automatically, on every query. |
| **Idempotency key** | A unique id sent with a write so that sending it twice still only writes once. |
| **HMAC** | A signature made with a secret key; proves a message wasn't forged or changed. |

---

## Further reading

| Document | What's in it |
|---|---|
| [docs/HACKATHON-ARCHITECTURE.md](docs/HACKATHON-ARCHITECTURE.md) | The hackathon build's architecture in detail |
| [docs/FLOW.md](docs/FLOW.md) | Which function calls which, per flow |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Every design decision and why (H-001…H-023) |
| [docs/CONSTRAINTS.md](docs/CONSTRAINTS.md) | Rules the code must never break |
| [docs/BUSINESS.md](docs/BUSINESS.md) | Business rules (fees, verification, hand-off) |
| [docs/E2E-VOICE-SCENARIOS.md](docs/E2E-VOICE-SCENARIOS.md) | 16 phone test scenarios with expected answers |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | The longer-term platform plan (after the hackathons) |
| [packages/travel-core/README.md](packages/travel-core/README.md) | The core library: rules it enforces, how to connect a bridge |

---

## Licence

[MIT](LICENSE)
