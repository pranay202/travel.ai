# FEATURE: traveller accounts and the booking email

Built 2026-12-26 by Claude Opus 5.5 (`claude-opus-5-5`). Decisions: H-039, H-040. Flow: FLOW.md H14.

## Scope (owner request)
"Build so that user would be able to login to the portal, talk to dora, and complete the booking. Also the admin should
be able to track this in the admin dashboard. Finally send the booking reference via email done either from UI or call."

## What was done
- **Sign-in** on `apps/traveller`: email, six-character code, name the first time. "Your trips" with change, cancel and
  "Email me the reference". `/talk` now needs a signed-in traveller.
- **Booking email** queued the moment a trip is booked, from the page or a call; `send_trip_email` tool.
- **Dashboard:** Bookings has Channel and Reference email columns and a "Booked" filter; Customers has Web account; the
  call and customer drawers list what was sent and whether it arrived.
- Migration `006_traveller_accounts.sql`; new module `travel_core/travellers.py`. The Twilio path is unchanged except for
  the prompt lines and tool above. No new dependency or vendor.

## Verified (2026-12-26)
- 38 new tests, all 423 pass.
- Live with Deepgram on a throwaway Postgres, emails written to a file: sign-up, a typed booking, its email before the
  conversation ended, reopening and cancelling the trip without giving a reference, the cancellation email; the same on
  the phone's prompt with typed turns (code email, code read back, then the reference). Dashboard pages and drawers.
- Browser: dark at desktop width, light at 375 px without sideways scroll.

## Not verified / known limits
- A real phone call, a person with a real microphone, and delivery through the real mail server.
- A phone trip whose email was never confirmed on a call does not appear in the account. Dora on the web page can still
  open it with its reference and a traveller's name.
- `travel-core seed` deletes all trips, travellers' own bookings included; accounts survive it.
- Dora says a payment link follows; none is sent (as before).
