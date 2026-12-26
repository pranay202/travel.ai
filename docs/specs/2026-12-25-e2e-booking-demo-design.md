# E2E International Booking Demo Script — Design

**Date:** 2026-12-25  
**Goal:** Hackathon demo showing a complete multi-city booking (NYC → Paris → Rome → NYC, 2 weeks) through the voice agent with realistic audio, end-to-end in under 3 minutes.

## Intent

Demonstrate the travel voice agent booking an authentic international itinerary with:
- Realistic TTS voice (sounds like a real caller)
- Real agent tool execution (flight search, hotel booking, car rental)
- Call recorded as if it were a live Twilio call
- Post-booking analytics on the admin dashboard

## Success Criteria

1. **Runs in one command** from project root with all services orchestrated
2. **Completes in under 3 minutes** with live audio playback
3. **Produces a real booking** with 3 legs (flights, hotels, cars)
4. **Admin dashboard shows** the call, transcript, booking confirmation, and itinerary
5. **Repeatable** — same demo can run multiple times with fresh data

## Non-Goals

- Video export or screen recording (shown live in browser)
- Real Twilio calls or Deepgram processing (simulated via websocket injection)
- Agent learning or conversation improvements

## Constraints

- Must work offline or with existing `.env` credentials (no new API keys)
- Audio must play through voice gateway's existing bridge (no separate player)
- Booking must use real travel-mcp tools and seed data
- Seed data must be isolated (don't pollute existing demo data)

## Approaches Considered & Decision

| Approach | Trade-off | Chosen? |
|----------|-----------|---------|
| Pre-recorded audio replay | Most realistic audio, but requires recording session | No — time-consuming |
| gTTS (Google TTS) | Free, natural voice, reproducible, regenerates each run | **Yes** |
| Transcript-only | Fastest, but doesn't feel like a real call | No — doesn't meet "looks real" requirement |

**Chosen:** gTTS audio + websocket event injection into voice gateway.

## How It Works

### 1. Orchestration (`demo_booking.py`)
```
start_postgres()
start_travel_mcp_server()
start_voice_gateway_server()
seed_demo_flights_hotels_cars()
run_booking_scenario()
display_dashboard_link()
```

### 2. Booking Scenario (scripted dialogue)
- **Speaker 1 (gTTS):** "Hi, I'd like to book a trip to Europe. Departing January 15 from New York, returning February 1."
- **Agent response:** Calls `search_flights` tool → lists options → books selected flight
- **Speaker 2 (gTTS):** "Great! What about hotels in Paris for 5 nights?"
- **Agent response:** Calls `search_hotels` tool → books 4-star hotel
- **Repeat:** Rome leg (flights + hotels) + car rentals for both cities
- **Speaker N (gTTS):** "Perfect, please confirm the full booking."
- **Agent response:** Calls `confirm_booking` tool → returns booking reference

### 3. Audio Delivery
- gTTS generates `.wav` files for each speaker turn
- Each audio chunk is converted to Deepgram-format audio events (PCM, 16-bit, 8kHz)
- Events injected directly into voice gateway websocket as if from Twilio Media Streams
- Voice gateway bridge processes audio → agent responds with tool calls
- Call is recorded in `travel_calls` table with full transcript

### 4. Analytics Output
- Script waits for call to complete
- Fetches call details, booking, and itinerary from `/admin/api`
- Prints to console: booking reference, itinerary, call metrics
- Opens admin dashboard at `http://localhost:8765/admin/` to live page

## Parts & Responsibilities

### Database & Seed (`packages/travel-core/travel_core/demo_booking.py`)
- One-time seed of flights, hotels, cars for the scenario dates (Jan 15–Feb 1, 2027)
- Isolated tenant (e.g., `demo-booking-tenant`) so it doesn't mix with existing demo data
- Clean up option: `--reset` drops and recreates the booking tenant

### Voice Generation (`packages/travel-core/travel_core/demo_booking.py`)
- Dialogue script with TTS prompts (gTTS library)
- Audio chunk conversion to Deepgram format
- Websocket event builder for voice gateway injection

### Voice Gateway Integration
- Existing `/media` endpoint accepts websocket connections
- Inject simulated Deepgram messages (`startInterimResults`, `speechStarted`, `audioData`, etc.)
- Bridge processes as if real call → agent responds → tool calls executed

### Call Recording
- Existing `calls`, `turns`, `tool_calls` tables in PostgreSQL
- Call auto-recorded via gateway logging to `tenant_id=demo-booking-tenant`
- Transcript built from agent tool calls and responses

### Admin Dashboard
- Existing `/admin/api/overview` and `/admin/api/calls` endpoints
- Dashboard displays new call + booking + itinerary
- One-click drill-in to full transcript

## What's Left to Builder

- Implement `demo_booking.py`: orchestration, TTS audio generation, websocket event injection
- Add CLI command: `travel-core demo-booking [--reset]`
- Verify websocket event format matches current bridge code
- Test audio → tool execution → booking end-to-end
- Document: how to run, expected output, how to reset

## Files to Create/Modify

**New:**
- `packages/travel-core/travel_core/demo_booking.py` (main script)
- `packages/travel-core/tests/test_demo_booking.py` (tests for audio generation, websocket events)

**Modify:**
- `packages/travel-core/travel_core/cli.py` (add `demo-booking` command)
- `pyproject.toml` (add `gTTS` dependency)
- `docs/features/FEATURE-e2e-seed.md` (update with booking scenario)

## Expected Timeline

Build: 2–3 hours (audio generation, event injection, testing)
