# travel-core

The shared core of travel.voice.ai: the one Postgres schema, the tool gateway, the mock travel system, the
Deepgram Voice Agent session and the call record. `apps/voice-gateway` (Twilio) and `apps/console` (admin UI) both
build on it; neither has its own database code.

**History:** written by Likita on 23 Dec 2026 as PR pranay202/travel.voice.ai#2, merged on 24 Dec 2026 with its own
commit and date. The merge folded in what the earlier `apps/travel-mcp` did (customers, flight search, new bookings,
call records) and replaced its separate database (DECISIONS.md H-022).

## What is here

| Part | Where | Does |
|---|---|---|
| Schema | `travel_core/migrations/` | `001` (PR) + `002_unified.sql`; tenant_id and forced RLS on every table |
| Speech + LLM | `travel_core/voice/` | One Deepgram connection per call: settings, audio, barge-in, function calls, filler lines, keep-alive |
| Tool gateway | `travel_core/tools/` | 13 tools, full-name verification, confirmation guard, timeouts, redaction, audit rows |
| Call record | `travel_core/calls.py` | Turns, latency, barge-ins, intent, outcome; written by `Conversation.close()` |
| Travel systems | `travel_core/travel/` | `backend.py` is the contract; `mock.py` implements it with two demo tenants |
| CLI | `travel_core/cli.py` | `travel-core migrate / seed [--history] / cancel-flight / chat` |
| Test fixtures | `travel_core/testing.py` | Throwaway Postgres, seeded backend, fake Deepgram; loaded by the root `conftest.py` |

## Run it (from the repository root)

Needs Python 3.12 and Postgres 14 or newer.

```bash
uv sync
```
```bash
export PATH=/usr/lib/postgresql/18/bin:$PATH   # initdb for the throwaway test database
```
```bash
uv run pytest -q packages/travel-core
```

To talk to the real agent by typing (uses Deepgram credit):

```bash
createdb travel_voice
```
```bash
cp .env.example .env   # then set DATABASE_URL and DEEPGRAM_API_KEY (one .env for the whole repo)
```
```bash
uv run travel-core migrate && uv run travel-core seed
```
```bash
uv run travel-core chat skyline
```

Demo callers verify with a reference and a passenger's **full name**: `BRV4K2` / Ananya Sharma (cheap fare, no
changes unless the airline cancels), `QTX7M9` / Daniel or Leela D'Souza (two passengers, changes cost money), and
`HBL3W8` / Marcus Reed on the `harborline` tenant. New bookings need no reference: ask for "a flight from Delhi to
Bengaluru", give everyone's first and last name, say yes, and the agent reads back the reference the system created.
To disrupt Sharma's flight, look up its id in `travel_flights` and run
`uv run travel-core cancel-flight skyline <flight_id>`. `seed` resets it all; `seed --history` also writes 60 days of
demo calls for the console.

## Connecting a media bridge

`apps/voice-gateway/src/voice_gateway/bridge.py` is the real one. In short:

```python
conversation = await gateway.start_conversation(tenant_id, "inbound", conversation_id=signed_id, call_sid=call_sid)
session = VoiceAgentSession(
    api_key,
    build_settings(conversation.tenant, "inbound"),
    conversation,
    Handlers(on_audio=play, on_barge_in=clear),
)
await session.start()  # raises VoiceAgentError: the call record closes as failed
running = asyncio.create_task(session.run())
await session.send_audio(chunk)  # 8 kHz mu-law, exactly as Twilio sends it
...
await session.close()
await running
await conversation.close(failed=False)  # writes the call record
```

`tenant_id` must come from the dialled number (`travel_core.db.resolve_tenant`) or a server-side job, never from the
caller.

## Rules the code enforces

- **No booking data before verification.** Only `find_booking` takes a reference, and it needs the first and last name
  of a passenger on it. Every other booking tool uses the verified booking. Two failures lock verification.
- **References are generated, never asked.** `commit_booking` creates the booking and its reference (6 characters, no
  0/O/1/I); no booking tool accepts one from the model. Only flights `search_flights` returned can be booked.
- **No write without a yes.** A commit needs, in order: a prepared quote, the agent speaking, then an unhedged yes as the
  caller's latest words. "Yes, but the later one" is refused and the agent asks again.
- **The caller pays what was read out.** If the price, seats or booking moved since, the commit is refused.
- **Writes happen once.** The confirmation id is the idempotency key, so retries return the first result.
- **Deepgram sends function calls before the caller has finished speaking.** Prepare, commit and handoff tools set
  `defer_until_eot` to wait. If a write is cancelled anyway, it finishes and the model is told.
- **Tenants are isolated by Postgres row-level security**, on every table; the only cross-tenant read is
  `resolve_tenant()`, which returns one id for one exact number.

## Known limits

- One flight per booking, one-way, and all passengers move together.
- The yes check understands English, plus "sí".
- Verified details, transcripts and prompts go to Deepgram and its hosted LLM providers. Check Deepgram's model
  improvement opt-out (`mip_opt_out`, not set here) before using real travellers' data.
