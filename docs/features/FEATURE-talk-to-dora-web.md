# FEATURE: "Talk to Dora" web page

Built 2026-12-26 by Claude Opus 5.5 (`claude-opus-5-5`). Decision: DECISIONS.md H-038. Flow: FLOW.md H13. Sign-in and
the booking email came after it: FEATURE-traveller-accounts-booking-email.md.

## Scope (owner request)
"All I have as of now is admin facing dashboard … want to build something for the user", then: "Do not remove the twilio
path. But build this as an additional functionality."

## What was done
- New app `apps/traveller` (`uv run traveller`, port 8020): a page where a traveller speaks or types to Dora, with a live
  transcript and cards for flights, hotels, cars, quotes, booked trips and flight status.
- Nothing changed in `apps/voice-gateway`, `apps/console` or `packages/travel-core`. No new dependency, no new vendor,
  no migration.
- Conversations are ordinary call records with direction `browser`, so the console lists them already.

## Tried / changed along the way
- "End conversation" was in the page header and scrolled out of reach; it now sits in the bar that stays on screen.
- After scrolling up, a sent message left the traveller away from the answer; sending now jumps to the newest message,
  and sentences added to an existing bubble scroll too.
- At 375 px the conversation was 409 px wide (the text box's natural width stretched the page grid), cutting off Send.
- Closing the socket of a tab that had already gone logged a traceback (Starlette raises `WebSocketDisconnect` there,
  not `RuntimeError`); `main._close()` now covers both.

## Verified (2026-12-26)
- 27 new tests (cards from real tool results, conversation against a fake Deepgram, page guards) and all 358 existing.
- Live with Deepgram on a throwaway Postgres: a typed New York–Paris booking from suggestion to reference; a spoken
  question streamed over the WebSocket (transcribed, greeting interrupted, spoken answer returned).
- The page's own microphone path in the browser, with recorded speech in place of the device: heard word for word. The
  resampler alone was checked at 16, 24, 44.1, 48 and 96 kHz.
- Browser: dark at desktop width, light at 375 px. A dropped tab frees its place in about 3 seconds.

## Not verified / next
- A person speaking into a real microphone, with echo from real speakers; Safari and Firefox.
- Running it on a public https host.
- Dora says a payment link will follow and may offer email or Telegram delivery, as on the phone; both depend on the
  same setup as the phone path (the courier runs in voice-gateway).
