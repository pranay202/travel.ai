# Business model and workflows

> Draft from the planning session (2026-12-19, Claude Opus 5.5). Items marked *assumed* need owner confirmation.

## Platform model (owner decision 2026-12-26, spec `docs/superpowers/specs/2026-12-26-dora-platform-console-design.md`)
- **We are the platform** (`travel.voice.ai`, tenant id `platform`, kind `platform`). Our one agent, **Dora**, is the
  mediator between the end customer and the tenants: she puts together the best mix of flights, hotels and cars for
  what the caller needs. The platform owns the phone number, the calls, the customers and the trips.
- **Tenants supply operational services** (Skyline flights, Lumen hotels, Roadway cars; kind `supplier`). They have no
  agents "at least at the current moment" and no phone numbers; a call can never reach a tenant directly.
- Harborline, the former seller of record, is folded into the platform account (migration 004).
- **The platform admin** sees everything: all tenants, all calls (services mentioned and booked per tenant, duration,
  customer details), bookings, revenue, the platform P&L, the average tenant P&L and Dora's performance.
- **A tenant** sees its own P&L and only the calls that mentioned or booked its services: date, length, outcome, what
  Dora did with it, its own confirmations and traveller names; never the caller's phone, email or transcript (rule 9).
- Every listing has a date range and pagination.

### Console access, excerpts, traveller delivery (owner decisions 2026-12-26, spec `docs/superpowers/specs/2026-12-26-rbac-traveller-delivery-design.md`)
- **D1. Two console roles only** (hackathon scope): `platform_admin` (everything, every tenant's workspace, audited) and
  `tenant_user` (its own Tenant workspace only). No support / finance split yet.
- **D2. Travellers get their booking info, call transcripts and trip info by email and Telegram,** within their own
  customer record only. Dora asks for an email and a Telegram phone number on the call and confirms them.
- **D3. Tenants may see a redacted excerpt** of the calls that touched their services, only when the platform admin
  turns it on for that tenant. Off by default. Turning it off deletes excerpts already shared.
- **D4. Telegram linking** is by a one-time deep link sent in an email to a confirmed address.
- **D5. Email confirmation:** Dora spells the address back and gets a yes; the first email to a new address carries only
  a 6-character code and no trip data; the address is confirmed when the caller reads the code back (same or later
  call).
- **D6. Transcripts** go only for calls that end after the contact was confirmed. Trip info may go at once.
- **D7. Send safety:** `DELIVERY_ALLOWLIST` (owner's address only while testing); any other address is recorded as
  `suppressed` and never sent. **Opened to everyone 2026-12-26 (owner decision):** the list is empty on the owner's
  machine, so any address can sign in on the web page and get email.

## Traveller delivery rules (owner-approved 2026-12-26)
1. A contact is saved only for a caller verified on the call (trip or booking, or a booking just made) and only after a
   spelled read-back and a clear yes (same guard as book / change / cancel).
2. Trip data and transcripts go only to **verified** contacts of **that customer**; checked again at send time
   (a revoked contact gets nothing). Suppliers never see a traveller's email or Telegram number.
3. Codes: 6 characters, 24 h, 5 tries (a wrong code counts against every live code of the customer), at most 3 code
   emails per address per day. Telegram links: 24 h, single use, private chats only; `/stop` revokes.
4. Adding a contact to a customer who already has a verified one sends a notice (masked address) to the old ones.
5. Delivered message bodies are not kept (`[sent]`); each message is sent at most once per dedupe key (at-least-once
   only if the courier dies mid-send).
6. **The booking reference is emailed as soon as a trip is booked, on the web page or on a call** (owner request
   2026-12-26), to every verified email of the trip's customer; on a call with no verified email yet, as soon as the
   code is read back. It is not sent again at hang-up unless the trip changed. On request it can be sent again.
7. **Web accounts** (owner request 2026-12-26): a traveller signs in on the web page with a code sent to their email (6
   characters, 10 minutes, one use, 5 tries). That address is then a verified contact, and everything they book on the
   page belongs to the account. Earlier phone trips join it only if the address was confirmed on a call.

## Platform money rules (owner decision 2026-12-26)
All amounts INR; day buckets in IST (`ADMIN_TZ`); constants in `travel_core/billing.py`.
1. **Plan fee:** each tenant pays **₹999 per calendar month**, accrued daily (₹999 ÷ days in that month).
2. **Per-minute charge:** **₹12 per call minute**, prorated by the second, charged only when the call made at least one
   successful write (book, change or cancel) at a tenant, split evenly across the distinct tenants written to on that
   call. Calls that write nothing are charged to no one; the platform carries their voice cost.
3. **Voice cost** of a call = its recorded `cost_usd` × **₹85 per USD** (fixed conversion).
4. **Platform income** = plan fees + per-minute charges + platform service fees (trip rule 10; not counted when
   refunded). **Platform cost** = voice cost of every call. **Profit** = income − cost. Amounts the platform collects on
   a trip and passes to tenants are not platform income (shown as "trip sales value").
5. **Tenant income** = what the tenant keeps from reservations created in the period: price held (flights: fare paid ×
   passengers; hotels and cars: amount); for a cancelled reservation, the price minus the refund its cancel write
   recorded (no recorded refund = treated as fully refunded); void = nothing; plus the change fees its write results
   recorded. *Reading by Claude Opus 5.5 of "net of refunds as recorded" (spec, left to the builder); owner may
   correct.* **Tenant cost** = its plan fee + its share of per-minute charges. **Tenant profit** = income − cost.
6. **Average tenant P&L** for a day = the mean over tenants of income, cost and profit that day.
7. Nothing is invoiced or paid in this build; every figure is computed on read and traces to a row and a rule above.

## What callers can do (v1 intents)
| Intent | Agent | Systems touched |
|---|---|---|
| New booking (flight / hotel / package) | Booking | GDS or tenant booking engine (search, hold, book) |
| Change or cancel booking | ManageBooking | Booking lookup, fare rules, change/cancel |
| Booking status, baggage, check-in, visa/policy questions | TravelInfo | Booking lookup, knowledge base |
| Talk to a person / complex case | HumanHandoff | SIP transfer to tenant desk, CRM case |

## Rules the system relies on
1. Caller must be verified (booking reference + **full name, first and last**, of a passenger on it, or a tenant-defined
   method) before any booking data is read or changed. *Owner rule 2026-12-24 (H-022): surname alone is not enough.*
2. Any write (book, change, cancel) needs the agent to read back the details and get explicit "yes" from the caller.
3. Payments are taken only via payment link or secure DTMF capture, never by voice.
4. Change/cancel fees come from the fare rules returned by the tenant's system, never computed by the LLM.
5. Transfer to a human when: caller asks twice, verification fails twice, tool errors twice, or sentiment turns negative
   (*assumed thresholds*).
6. A new agent version can go live only after its required simulator suite passes the tenant's threshold.
7. **Booking references are generated by the booking system when a booking is made, and read back to the caller.**
   The agent never asks a caller to supply a reference for a new booking. New bookings need every traveller's first
   and last name; the lead traveller becomes the customer record (an email already on file links to that customer).
   *Owner rule 2026-12-24 (H-022).*


### Trip packages (owner decision 2026-12-25, spec `docs/superpowers/specs/2026-12-25-multi-tenant-trip-packages-design.md`)
One call books, changes or cancels a whole trip assembled from several tenants. All amounts in INR.
1. **Seller of record.** The platform (which owns every call, see "Platform model") sells the trip, holds the customer
   and the trip reference, and takes payment (payment link, unchanged). Tenants hold the reservation and their own
   rules.
2. **One read-back, one yes** for a new trip, itemised with a total. Each later change/cancel has its own read-back
   and yes.
3. **Fees always come from the item's supplier** (extends rule 4 to hotels and cars).
4. **Flights (Skyline):** fare classes Basic (no change, no refund), Standard (change fee ₹4,000, cancel fee ₹7,000),
   Flex (+₹9,000 supplement, free change, cancel fee ₹2,000). Airline-cancelled flight: free change or full refund.
5. **Hotels (Lumen):** *Flexible* — free change/cancel until 48 h before check-in (pay or get back the difference on a
   change); inside 48 h no change, cancel costs the first night. *Non-refundable* — 15% cheaper; no change, no refund.
6. **Cars (Roadway):** *Flexible* — free change/cancel until pickup. *Saver* — 10% cheaper; change fee ₹2,000, cancel
   fee one day's rate. No change or cancel after pickup.
7. **Hotel price** = nightly rate × nights × rate multiplier. **Car price** = daily rate × days × rate multiplier.
   Hotel price is per room (1–2 guests); a party of 3+ is refused with a clear message in this build.
8. **Void on failed package** — if one item of a new trip is refused at commit, the items already made under the same
   confirmation are voided free of charge (within 30 minutes of being made) and no trip is written.
9. **Data to suppliers** — traveller names and trip dates only; never the caller's phone or email.
10. **Seller service fee:** the platform charges **₹999 per traveller**, once per new trip, read back as its own line
    above the total. Not charged on changes or when items are added to an existing trip. Non-refundable on
    cancellation (item or whole trip) except when the trip is cancelled because an airline cancelled a flight leg;
    never charged when a package fails and is voided. Kept only in the seller's records; stored per seller
    (`tenants.service_fee_per_traveller`, 0 = none). (Tenants make no direct sales through the platform.)

## Tenant workflows
1. **Onboard** — sign up, create organisation, invite team, set region and retention.
2. **Connect** — add integrations (GDS / booking engine / CRM), upload knowledge documents.
3. **Configure** — create agent, persona, languages, voice, tools, STT preference, handoff numbers.
4. **Test** — run simulator suites; talk to the draft in the browser.
5. **Publish & route** — publish version; attach phone numbers / web widget.
6. **Operate** — monitor live calls, review conversations, QA scoring, analytics, iterate.

## KPIs shown on the dashboard
Containment rate, transfer rate, booking conversion, average handle time, voice-to-voice latency p50/p95, cost per call,
STT accuracy per provider, simulator pass rate per version.

## Demo data (hackathon build)
Seeded by `uv run travel-core seed` from `packages/travel-core/travel_core/travel/seed.json`; nothing is a real
airline, hotel, company, person or booking. All four tenants price in INR. *Owner decision 2026-12-25: the old
Skyline-domestic / Harborline-USD seed is deleted and rebuilt around trips.*
- **travel.voice.ai** (`platform`, agent **Dora**, voice Aura-2 Thalia, dialled number **+15708322674**, service fee
  ₹999 per traveller) sells trips from **Skyline Airways** (`skyline`, flights), **Lumen Hotels** (`lumen`, Paris +
  Rome hotels) and **Roadway Rentals** (`roadway`, Paris + Rome cars). Tenants have no agent and no number.
  *Owner request 2026-12-26: stale seed data removed.* Skyline's former direct bookings (BRV4K2, QTX7M9, NVR6P3,
  KJW8T5, MHX4R7, ZHT5N8, DPT2W7, CXL9P4, FMY4Q8) are now flight-only platform trips with the same references, beside
  the six mixed trips (HTR4F7 … HCX9M3): 15 seeded trips, every reservation sold by the platform. Call records answered
  by a tenant's own agent before the platform model are deleted by migration 004.
- `seed --history` also writes each tenant's side of the 60 demo days: SK900–SK999 flights (no seats, never
  offered), `DEMO-` reservations and their writes, and demo partner call rows, so tenant P&L and calls are not empty.
- New-booking flight price per passenger = base fare + fare-class supplement (Basic +0, Standard +0, Flex +₹9,000).
