# Demo video script (3 minutes)

> Written 2026-12-26 by Claude Opus 5.5 (`claude-opus-5-5`). Main target: the **Cosmicraft** video (≤ 3 min; scoring:
> Idea 40%, **UI/UX 25%**, Deployment 15%, Presentation 10%). The Twilio cut is at the end.
> Planned length **2:58**; the live call (section 3) is the part to trim if a take runs long. Narration runs at about 150 words a minute; the word counts below keep every
> section inside its slot.

**Assumes the Dora build has landed** ([spec](superpowers/specs/2026-12-26-dora-platform-console-design.md)). If it
hasn't, use the [fallback swaps](#fallback-if-dora-isnt-built-yet).

## At a glance

| Time | Section | On screen | Point it makes |
|---|---|---|---|
| 0:00–0:15 | 1. Problem | Phone ringing at night, title card | A real, overlooked problem |
| 0:15–0:38 | 2. What it is + business model | One slide: Dora in the middle, suppliers around her | Who pays, for what |
| 0:38–1:33 | 3. Live call | Call audio, captions, tool-call ticker | Multi-step autonomy, one yes |
| 1:33–1:58 | 4. Console | Calls → drawer → tenant view → P&L | UI/UX, proof it really happened |
| 1:58–2:40 | 5. How it works | Architecture diagram | Technical depth, safety |
| 2:40–2:58 | 6. Close | Unit economics + roadmap + URL | Impact, what's next |

---

## 1. Problem (0:00–0:15) · ~35 words

**On screen:** dark room, a phone ringing, clock reads 11:04 PM. Title card: *travel.voice.ai*.

> **VO:** It's eleven at night. A family wants New York to Paris: flights, a hotel, a car. That's three companies and
> three websites, or one travel desk that closed at six. Those calls just go unanswered.

## 2. What it is and how it makes money (0:15–0:38) · ~55 words

**On screen:** one slide. Dora's avatar in the centre; three supplier tiles around her: **Skyline** (flights),
**Lumen** (hotels), **Roadway** (cars). Bottom strip: *₹999 / month + ₹12 / call minute, billed only when a call
books your service*.

> **VO:** Meet Dora, a voice agent that answers the phone, plans the whole trip across suppliers, and books it in one
> call. We're the platform. Airlines, hotels and car companies join as tenants and supply the inventory. They pay
> ₹999 a month plus ₹12 a minute, and only for calls that actually book their services.

## 3. Live call (0:38–1:33) · real audio, cut tight

**On screen:** the call, with captions. A thin ticker along the bottom lights up each tool as it runs:
`search_flights → search_hotels → search_cars → prepare_trip → commit_booking`. Cut the waits between searches,
but **keep one "One moment, let me check that"** so viewers see the filler that covers tool latency.

Pre-record this (see the checklist). Expected dialogue, from seed scenario T1 cut down to three items:

> **Caller:** Hi, I need a trip for two, Asha and Vikram Rao. New York to Paris on January 15th, with a hotel and a
> car for five nights.
>
> **Dora:** *(searches; offers flights with fares, then hotels, then cars)*
>
> **Caller:** The nine a.m. flight, Standard fare. The Saint-Germain, flexible rate. And the economy car, flexible.
>
> **Dora:** *(one itemised read-back)* SK101 New York to Paris, 15 January, 9 a.m., Standard, two travellers: 88,000
> rupees. Lumen Saint-Germain, five nights, flexible: 95,000. Roadway economy car, 15 to 20 January, flexible:
> 19,000. Service fee for two travellers: 1,998. Total 2 lakh 3 thousand 998 rupees. Shall I book it?
>
> **Caller:** Yes.
>
> **Dora:** Done. Your trip reference is *(reads six characters in the phonetic alphabet)*.

**Overlay as the reference is read:** *3 suppliers · 1 read-back · 1 yes · ~40 seconds*. No VO in this section;
let the call speak.

## 4. Console (1:33–1:58) · ~50 words

**On screen, in this order (one smooth take, no hunting for buttons):**

1. **Calls** page: the call just made sits at the top, outcome **booked**.
2. Open its **drawer**: redacted transcript on the left, tool timeline with durations on the right, reply latency.
3. Switch the workspace to **Lumen**: the Saint-Germain stay is there, *sold by the platform*, with no caller phone
   or email.
4. Back to **Platform → Overview**: platform P&L and the average tenant P&L chart.

> **VO:** Seconds after hang-up, the call lands in the console: transcript, every tool Dora used, and how fast she
> replied. Each supplier sees only its own reservation, never the caller's phone or email. And the platform sees
> the business: revenue per tenant, call costs and profit, from the same records the agent wrote.

## 5. How it works (1:58–2:40) · ~95 words

**On screen:** the architecture diagram, highlighting each box as it's named:
`Phone → Twilio Media Streams → voice-gateway (FastAPI) → Deepgram Voice Agent (Flux · Claude Haiku 5.5 · Aura-2)`
and, below it, `tool gateway (18 tools) → Postgres with row-level security → supplier hop (audited)`.

> **VO:** Twilio Media Streams carries the audio to our FastAPI gateway. It checks Twilio's signature and picks the
> company from the number dialled, never from what the caller says. Deepgram's Voice Agent does the talking: Flux
> listens and detects turn ends, Claude Haiku 5.5 thinks, with GPT-5.4-mini as a fallback, and Aura-2 speaks. The
> model never touches data. It calls eighteen typed tools, and every booking goes prepare, read back, a clear yes,
> then an idempotent commit. Postgres row-level security walls off each tenant, and the only path between them is
> an audited supplier hop.

## 6. Close (2:40–2:58) · ~40 words

**On screen:** three lines appear one by one, then the repo and deployment URLs.
*≈ ₹7.4 / min to run · ₹12 / min to sell · open 24/7*
*Next: outbound calls when a flight is cancelled · warm hand-off to a human*

> **VO:** It costs about seven rupees a minute to run and sells for twelve. Next up: Dora calls you when an airline
> cancels your flight, and hands you to a person when you need one. Dora: the travel desk that never closes.

---

## Before recording

1. `uv run travel-core migrate && uv run travel-core seed --history` **on the recording day** (dates are relative to
   the seed day; seeding wipes earlier calls' bookings, so re-seed between takes).
2. **Rehearse the call by text first:** run the dialogue through `uv run travel-core chat` and confirm the read-back
   prices and total match section 3. If the Dora build changed or dropped the ₹999-per-traveller service fee, fix the
   fee line and the total (without it: ₹2,02,000).
3. A **real Twilio call on the trip tools is not verified yet** (HANDOVER, 2026-12-25). Do a throwaway call first.
   Tunnel up, `PUBLIC_HOST` current, Twilio webhook pointed at `https://<host>/twiml/inbound`.
4. Record the call with the console already open on **Calls**, so section 4 can start on the fresh row.
5. Screen-record at 1920×1080, browser zoom 125% so the console reads on a phone. Royalty-free music only (or none).
6. Check the cost numbers in section 6 against the Twilio and Deepgram consoles. They're list-price estimates
   ($0.0875/min × ₹85/USD ≈ ₹7.4).

## Fallback if Dora isn't built yet

The script works on today's build (`ADMIN_TENANT_ID=harborline`) with these swaps:

| In the script | Say instead |
|---|---|
| Dora / "we're the platform" | Theo, Harborline Travel's agent; Harborline sells trips built from three supplier companies |
| ₹999/month + ₹12/min (section 2, 6) | Drop the platform-pricing line; say "suppliers keep their own rules and fees, Harborline adds a ₹999 service fee per traveller" |
| Platform → Overview, P&L (section 4) | Overview KPIs: calls, bookings, latency |
| Workspace switch to Lumen | Restart the console with `ADMIN_TENANT_ID=lumen` and cut to it |

## Twilio cut (January, < 3 min)

Their rules want the call working inside the first 10–15 seconds and score Technology, Design, Impact and
Innovation equally. Reorder: **3 → 1 → 5 → 4 → 6**, drop most of section 2 into one line, and in section 5 name
the Twilio parts explicitly: signed webhook, `<Connect><Stream>`, barge-in via `clear`, browser calls on the Voice
JS SDK, and REST outbound once it's built.

## Likely judge questions (keep answers to one breath)

- **What stops the AI booking the wrong thing?** It can't write without a prepared quote it read back and a clear
  yes; commits are idempotent, so a repeated yes never double-books.
- **Can it take card details?** No. Payment goes by link; transcripts and tool arguments are redacted before storage.
- **What if the LLM provider goes down?** Deepgram falls back from Claude Haiku 5.5 to GPT-5.4-mini mid-call.
- **How do suppliers trust you with their data?** Row-level security per tenant, a two-sided grant for every supplier
  hop, an audit row per hop, and suppliers only ever get traveller names and dates.
- **Is the inventory real?** Not yet: mock suppliers with real-shaped rules (fare classes, flexible vs
  non-refundable). The tool gateway is the seam where a GDS or booking engine plugs in.
