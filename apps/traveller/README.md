# traveller

The "Talk to Dora" page: a traveller opens it in a browser and speaks or types to the same agent that answers the
phone. It is an addition to the Twilio path, not a replacement: `apps/voice-gateway` does not know it exists, and no
Twilio account, number or verified caller is involved here.

    uv run travel-core migrate        # once per database (from the repo root)
    uv run travel-core seed           # demo trips, flights, hotels, cars
    uv run traveller                  # http://127.0.0.1:8020

Needs `DATABASE_URL`, `DEEPGRAM_API_KEY` and `SMTP_*` in the root `.env`. Every conversation uses Deepgram credit.

Travellers sign in with a code sent to their email (`account.py`, rules in `travel_core/travellers.py`); there are no
passwords. Their bookings belong to the account, and the reference is emailed as soon as a trip is booked. This app
sends queued emails itself, so `voice-gateway` need not be running. While `DELIVERY_ALLOWLIST` is set, only the addresses
in it can sign in or get email.

How it works: the page opens a WebSocket to `/talk` and sends 16-bit PCM microphone audio or typed text. `talk.py`
runs one travel-core `VoiceAgentSession` for it and sends back Dora's audio, the transcript, and cards built from tool
results (`cards.py`). Verification, the prepare / yes / commit rule, tenant isolation and the call record all stay in
travel-core, so these conversations appear in the console with direction "browser".

Guards (root `.env`, all optional): `WEB_TALK_ENABLED` (kill switch), `WEB_MAX_SESSIONS` (2 at once),
`WEB_MAX_SESSION_SECONDS` (600), `WEB_SESSIONS_PER_HOUR` (20 per address), `WEB_CODES_PER_HOUR` (10 per address), `WEB_ALLOWED_HOSTS`
(`localhost,127.0.0.1`; add the public host name before putting it online). Browsers only allow the microphone on
`localhost` or over https.
