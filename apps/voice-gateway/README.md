# voice-gateway

The Twilio edge of travel.voice.ai. `POST /twiml/inbound` checks the Twilio signature, finds the tenant from the
dialled number (database table `tenant_numbers`), and answers with TwiML that opens a signed Media Stream to
`/media`. Each stream gets a `Bridge` that pipes audio between Twilio and a travel-core `VoiceAgentSession`
(Deepgram Voice Agent). Tools, consent checks and the call record all run inside travel-core.

    cp .env.example .env              # at the repo root: PUBLIC_HOST, TWILIO_AUTH_TOKEN, DEEPGRAM_API_KEY, DATABASE_URL
    uv run travel-core migrate        # once per database (from the repo root)
    uv run travel-core seed           # demo tenants, flights, bookings, phone numbers
    uv run voice-gateway              # http://127.0.0.1:8010 (expose with cloudflared for Twilio)

Guards: `CALLS_ENABLED` (kill switch), `MAX_CALL_SECONDS`, `MAX_CONCURRENT_CALLS`.
