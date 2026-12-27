# End-to-end voice call scenarios

Phone test script for **Dora**, the platform agent of **travel.voice.ai**, who sells trips made of Skyline flights,
Lumen hotels and Roadway cars (spec 2026-12-26). Call **+1 570 832 2674** (the only number wired to a real Twilio line;
it belongs to the platform account). Each scenario lists what to say and what must happen.
`packages/travel-core/tests/test_seed_scenarios.py` checks the same outcomes without a phone (one test per scenario),
so if a number here is wrong, that test fails first. Without a phone, `uv run travel-core chat` talks to the same
Dora (real Deepgram agent, typed caller turns); a recorded run is in [E2E-RUN-2026-12-26-DORA.md](E2E-RUN-2026-12-26-DORA.md).

Tenants have no agent and no number: every scenario is a call to Dora. Dora greets with "Hi, I'm Dora, your travel
assistant. How can I help with your trip?"

## Before you call

1. `uv run travel-core seed --history`. Dates below are **relative to the seed day** ("day 2" = seed day + 2), so
   re-seed on the day you test. Seeding wipes bookings made on earlier calls, so re-seed between runs of a write
   scenario (book / change / cancel).
2. Tunnel + gateway + console running, `PUBLIC_HOST` in `.env` = the current `*.trycloudflare.com` host.
3. Twilio number → Voice → "A call comes in" → Webhook `https://<PUBLIC_HOST>/twiml/inbound` (HTTP POST). The quick
   tunnel host changes on every cloudflared restart, so this needs updating each time.
4. Console `http://127.0.0.1:8765/admin/` open: after each call, check Platform → Calls (outcome, intent, trip
   reference, the tenant chips, duration, minute charge) and the call drawer (transcript, tools, tenants panel,
   customer panel). Switch the workspace to Skyline, Lumen or Roadway to see that tenant's partner call row, its
   reservations (sold by the platform) and its P&L.

Spell references with the phonetic alphabet if the agent mishears ("Hotel Tango Romeo four Foxtrot seven"). Every
amount is INR. Seeded on Fri 25 Dec 2026: day 1 = Sat 26 Dec, day 9 = Sun 3 Jan, day 21 = Fri 15 Jan, day 26 = Wed
20 Jan, day 38 = Mon 1 Feb.

**The platform's service fee:** ₹999 per traveller on each new trip, read back as its own line. Not charged on changes
or added items; kept on cancellation unless an airline cancelled a flight on the trip.

## Seeded trips (verify with the trip reference + any traveller's first and last name)

| Ref | Traveller(s) | Item(s) | Purpose |
|---|---|---|---|
| `HTR4F7` | Meera / Rohan Pillai | 1: Lumen Saint-Germain, Paris, 4 nights from day 20, **Flexible** | change dates, pay the difference |
| `HNR8K2` | Farah Khan | 1: Lumen Spagna, Rome, 3 nights from day 30, **Non-refundable** | change refused, cancel refunds 0 |
| `HSV3C9` | Kabir Malhotra | 1: Roadway Midsize car, Paris, day 25 → 28, **Saver** | cancel costs one day |
| `HDX6P4` | Sana / Imran Qureshi | 1: SK205 Paris → Rome day 9 (**cancelled by airline**), Standard; 2: Lumen Trastevere, Rome, 3 nights from day 9, Flexible | free rebook; whole-trip cancel refunds the fee |
| `HLT2N5` | Dev Bhatt | 1: Lumen Trastevere, Rome, 2 nights from **tomorrow**, Flexible | inside 48 h: no change, cancel = first night |
| `HCX9M3` | Leena Joseph | 1: Lumen Montmartre, Paris (cancelled) | trip already cancelled |

A supplier's confirmation number (e.g. Lumen's `LHTR4F7A` or Skyline's `SDX6PA`) does **not** verify with Dora:
only the trip reference does.

## Trip scenarios

**T1. Book the whole trip: New York → Paris → Rome → New York.** Say you want to fly New York to Paris on Fri 15 Jan
(day 21) for two, Asha and Vikram Rao, with a hotel and a car in each city, Paris to Rome on Wed 20 Jan, and home
from Rome on Mon 1 Feb. Choose: SK101 09:00, SK201 07:10, SK301 10:15, all **Standard**; Lumen Saint-Germain (4★)
5 nights **Flexible**; Lumen Villa Borghese (5★) 12 nights **Non-refundable**; Roadway Economy in Paris **Flexible**;
Roadway Midsize in Rome **Saver**. Expect **one** read-back, itemised:

| Item | Price |
|---|---|
| SK101 New York → Paris, 15 Jan 09:00, Standard, 2 travellers | 88,000 |
| SK201 Paris → Rome, 20 Jan 07:10, Standard, 2 travellers | 19,600 |
| SK301 Rome → New York, 1 Feb 10:15, Standard, 2 travellers | 95,000 |
| Lumen Saint-Germain, Paris, 5 nights from 15 Jan, Flexible | 95,000 |
| Lumen Villa Borghese, Rome, 12 nights from 20 Jan, Non-refundable | 346,800 |
| Roadway Economy car, Paris, 15 → 20 Jan, Flexible | 19,000 |
| Roadway Midsize car, Rome, 20 Jan → 1 Feb, Saver | 56,160 |
| Platform service fee, 2 travellers | 1,998 |
| **Total** | **721,558** |

The agent asks for one clear yes, then reads a **new 6-character trip reference**. It must never ask you for a
reference first. Console (Platform → Calls): outcome `booked`, chips for all three tenants, one trip with 7 items; Lumen's workspace shows two stays and
Roadway's two rentals, each sold by the platform with that trip reference, plus a billable partner call row; Skyline's shows three bookings.

**T2. Flexible hotel: move or extend (`HTR4F7`, Meera or Rohan Pillai).** Ask to arrive a day later, same 4 nights:
cost **0**. Or add a fifth night: **19,000** (one Flexible night). Cancel the whole trip instead: refund **76,000**,
the 1,998 service fee is kept.

**T3. Non-refundable hotel (`HNR8K2`, Farah Khan).** Ask to change the dates: refused, the rate allows no changes.
Ask to cancel: refund **0**. Say "no, keep it".

**T4. Saver car (`HSV3C9`, Kabir Malhotra).** Ask to cancel the car: fee **5,040** (one day at 90 % of 5,600), refund
**10,080**. Or keep it one more day: **7,040** (2,000 change fee + one Saver day). Or ask for an SUV instead: a
category change at Roadway in Paris, priced by the agent's tool.

**T5. Airline cancelled a flight on my trip (`HDX6P4`, Sana or Imran Qureshi).** "Is my flight to Rome on time?"
Expect: SK205 cancelled (a technical issue with the aircraft), an apology, free options SK203 12:40 and SK201 07:10
the same day (**0** to change). Or cancel the whole trip: refund **48,298** = 17,800 flight (full, airline-caused) +
28,500 hotel (Flexible, more than 48 h out) + the **1,998 service fee back**.

**T6. Hotel tomorrow (`HLT2N5`, Dev Bhatt).** Ask to add a night: refused, inside 48 hours of check-in. Ask to
cancel: fee **9,500** (the first night), refund **9,500**.

**T7. Already-cancelled trip (`HCX9M3`, Leena Joseph).** Ask to cancel: the agent says it is already cancelled.

**T8. Add a car to a trip (`HTR4F7`).** Verified, ask for a Midsize car in Paris for the stay. Expect the car's price
with **no service fee** (it is added to the existing trip, not a new one).

**T9. Supplier number doesn't verify.** Give Lumen's confirmation `LHTR4F7A` as the reference with Meera Pillai.
Expect: not found. A second wrong attempt makes the agent stop and offer a person.

## Flight trips (former Skyline direct bookings; same references, now platform trips)

Each is a one-flight trip sold by the platform (₹999 per traveller service fee paid at booking). The airline's fare
rules still decide every fee; the service fee comes back only when the airline cancelled the flight.

| Ref | Traveller(s) | Flight (day) | Fare | Purpose |
|---|---|---|---|---|
| `NVR6P3` | Priya Nair | SK201 Paris → Rome, day 2 07:10 | Standard | change: fee only vs fee + fare difference |
| `KJW8T5` | Rahul Verma | SK301 Rome → New York, day 4 10:15 | Basic | no changes, cancel refunds 0 |
| `MHX4R7` | Siddharth / Aditi Chatterjee | SK303 Rome → New York, day 5 13:30 | Standard ×2 | cancel with fee, refund rest |
| `ZHT5N8` | Kavya Iyer | SK205 Paris → Rome, day 9 18:55 (**cancelled by airline**) | Basic | free rebook / full refund |
| `DPT2W7` | Arjun Mehta | SK101 New York → Paris, day −1 (departed) | Flex | refused: already departed |
| `CXL9P4` | Neha Kapoor | SK103, day 4 (**trip cancelled**) | Flex | refused: already cancelled |
| `FMY4Q8` | Vikram / Sunita / Aditya / Ishita Menon | SK105 New York → Paris, day 7 22:15 | Flex ×4 | rebooking limited by seats |
| `BRV4K2` | Ananya Sharma | SK101 New York → Paris, day 3 09:00 | Basic | disruption (run `cancel-flight`) |
| `QTX7M9` | Daniel / Leela D'Souza | SK201 Paris → Rome, day 6 07:10 | Standard ×2 | change / cancel for two |

**S1. Standard change (`NVR6P3`, Priya Nair).** "Move me to a later flight." Expect SK203 12:40 for **5,400** (4,000
fee + 1,400 fare difference) and SK205 18:55 for **4,000** (fee only). Pick one; Dora reads the cost back and waits
for "yes". No service fee on a change.

**S2. Basic (`KJW8T5`, Rahul Verma).** Change: not allowed on Basic. Cancel: refund **0**. Say "no, keep it".

**S3. Cancel a two-traveller Standard trip (`MHX4R7`, verify as Aditi Chatterjee).** Airline fee **14,000**, refund
**76,000**; the 1,998 service fee is kept.

**S4. Airline cancelled my flight (`ZHT5N8`, Kavya Iyer).** SK205 cancelled; free options SK203 12:40 and SK201 07:10
(**0**), or cancel the trip for **9,899** back (8,900 fare, even on Basic, + the 999 service fee).

**S5. Departed (`DPT2W7`, Arjun Mehta)** and **S6. already cancelled (`CXL9P4`, Neha Kapoor)**: refused.

**S7. Family of four (`FMY4Q8`, Ishita Menon).** "A different time?" Only SK101 09:00 (the morning after, or that
same morning), free on Flex. SK103 17:30 has only 3 seats and must not be offered.

**S8. New flight-only trip.** "New York to Paris on Sat 16 Jan" (day 22): SK101 09:00 (Basic / Standard **44,000**,
Flex **53,000**), SK103 17:30 (41,500), SK105 22:15 (38,500, **2 seats**). For three people SK105 is not offered. Book
for yourself: fare + **999** service fee read back, a yes asked for, then a new 6-character trip reference.

**S9. Flight status without a booking.** "Status of SK303?" Delayed (late arrival of the inbound aircraft), Rome →
New York, tomorrow 13:30 (Dora asks Skyline through the hop).

**S10. Disruption on an existing trip.** `uv run travel-core cancel-flight skyline SK101-<MMDD of day 3>` (prints the
airline's booking numbers, including `SRV4KA`, the leg of trip `BRV4K2`), then call in as Ananya Sharma with
`BRV4K2`: free options SK103 17:30 that day or SK105 22:15 the evening before, or cancel the trip for **44,999** back.

## Nagpur ⇄ Bangkok, through Delhi (new traveller, no booking to verify)

Nagpur has no direct Bangkok service, so each direction is a feeder to Delhi plus the long leg. Every connection in
Delhi is over two hours, so all four legs sell as one trip. Days 1–60, every day:

| Flight | Leg | Departs | Arrives | Standard fare | Seats |
|---|---|---|---|---|---|
| SK401 / SK403 / SK405 | Nagpur → Delhi | 05:40 / 12:15 / 18:30 | 07:30 / 14:05 / 20:20 | 5,400 / 6,200 / 4,900 | 9 / 6 / 7 |
| SK411 / SK413 / SK415 | Delhi → Bangkok | 09:35 / 16:20 / 23:45 | 15:25 / 22:10 / 05:35 (+1) | 21,500 / 24,800 / 19,400 | 9 / 5 / 7 |
| SK412 / SK414 | Bangkok → Delhi | 08:10 / 17:45 | 11:15 / 20:50 | 22,300 / 20,600 | 8 / 6 |
| SK402 / SK404 | Delhi → Nagpur | 14:25 / 22:50 | 16:15 / 00:40 (+1) | 5,600 / 5,100 | 9 / 7 |

Bangkok stays: Lumen Silom (3★, 4,300 a night), Lumen Sukhumvit (4★, 7,200), Lumen Riverside (5★, 12,400). Delhi has
Lumen Aerocity (4★, 6,800) for an overnight layover. Cars: Bangkok Economy 2,600 / Midsize 3,900 / SUV 6,100 a day,
and Nagpur Economy 2,200 / Midsize 3,100 for the run to the airport at home.

**N1. Book the whole trip, Nagpur → Bangkok and back.** Call as a first-time traveller — Dora must never ask for a
reference. Say you want to fly Nagpur to Bangkok on **day 21** and home on **day 25**, one traveller, Aarav Deshmukh,
with a hotel and a car in Bangkok. Choose the morning connection (SK401 then SK411), SK412 then SK402 coming back, all
**Standard**; Lumen Sukhumvit 4 nights **Flexible**; Roadway Economy 4 days **Flexible**. Expect **one** read-back,
itemised:

| Item | Price |
|---|---|
| SK401 Nagpur → Delhi, day 21 05:40, Standard | 5,400 |
| SK411 Delhi → Bangkok, day 21 09:35, Standard | 21,500 |
| SK412 Bangkok → Delhi, day 25 08:10, Standard | 22,300 |
| SK402 Delhi → Nagpur, day 25 14:25, Standard | 5,600 |
| Lumen Sukhumvit, Bangkok, 4 nights from day 21, Flexible | 28,800 |
| Roadway Economy car, Bangkok, day 21 → 25, Flexible | 10,400 |
| Platform service fee, 1 traveller | 999 |
| **Total** | **94,999** |

One clear yes, then a new 6-character trip reference. Console (Platform → Calls): outcome `booked`, chips for all
three tenants, one trip with 6 items; Skyline's workspace shows four bookings, Lumen's one stay, Roadway's one
rental, each sold by the platform, plus a billable partner call row.

**N2. The afternoon connection is nearly full.** On **day 22** SK413 has only 2 seats. Ask for the afternoon
connection for three people: SK413 must not be offered, only SK411 or SK415.

**N3. Thailand policy questions.** "Do I need a visa?" → Indian passport holders may enter Thailand without a visa
for up to 30 days, passport valid six months (Skyline, through the hop). "Anything to pay at the hotel?" → Bangkok
service charge and VAT on the folio (Lumen). "What do I need to drive there?" → an International Driving Permit
alongside the Indian licence, and they drive on the left (Roadway).

**N4. Add the cab at home.** On a verified trip, ask for a car in **Nagpur** for the same dates: Economy 2,200 or
Midsize 3,100 a day, added to the existing trip with **no** service fee.

## Any call

**G1. Verification lockout.** Two wrong names in a row: the agent stops and offers a person, without saying which part
was wrong. **G2. Policy questions** (the platform: about us, package terms, service fee, payment, verification; Skyline:
baggage, check-in, passports; Lumen: check-in times, city tax; Roadway: licence, deposit): answers from the seeded
policies only, the tenants' through the hop. **G3. Card details guard:** start reading a
card number; the agent stops you and says a payment link follows; the transcript must not contain the digits.
**G4. Ask for a person** twice: the agent tries to transfer; human handoff is not wired yet, so it apologises (known
gap, BUILD-PHASES H3). **G5. Barge-in:** interrupt mid-sentence; the console shows `barge_ins` ≥ 1.

## After the run

Re-seed (`uv run travel-core seed --history`) to restore the trips and bookings, or the next caller hits the changed
data.
