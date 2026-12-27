# Nagpur → Bangkok via Delhi: seed inventory (design)

Date: 2026-12-26 · Owner decision: "Via Delhi" (2026-12-26)

## Intent and why

A first-time caller with no booking history must be able to ring Dora and buy a whole trip from **Nagpur to
Bangkok** — flights, a hotel and a car — in one call. Dora can only sell what the supplier tenants hold, so the
inventory has to exist in the seed before the call. The route is the owner's own city pair; the existing seed only
covers New York / Paris / Rome, so no Indian or Asian inventory was bookable at all.

## Goals

- `search_flights` finds Nagpur → Bangkok and the way back, as a connection through Delhi.
- `search_hotels` finds Bangkok rooms, `search_cars` finds Bangkok cars and a Nagpur car for the airport run.
- A whole round trip (4 flight legs + hotel + car) prices, reads back once and commits like any other trip, with the
  ₹999-per-traveller service fee charged once.
- The voice test script gets a new scenario with the exact read-back total, pinned by a test.

## Non-goals

- No new tenant, no new supplier, no new grant: Skyline, Lumen and Roadway already serve the platform.
- No code change. Inventory is data in `seed.json`; the seeder, the search tools and the pricing rules are untouched.
- No new fare classes or rate plans. Basic / Standard / Flex and Flexible / Non-refundable / Saver apply unchanged.
- Not a business-rule change (CONSTRAINTS.md §11): same fee, same fare rules, only new rows.

## Anti-goals

- Dora must not be able to sell an impossible connection. Every outbound feeder lands in Delhi with at least two
  hours before its onward departure, and every inbound long leg lands before its feeder home.
- No change to existing seeded trips or their prices: the Paris / Rome scenarios in docs/E2E-VOICE-SCENARIOS.md must
  keep passing with the same numbers.

## Approaches

1. **Direct Nagpur → Bangkok flights.** One flight item per direction, shortest read-back, simplest demo call. Not
   what the real route looks like: Nagpur has no direct Bangkok service.
2. **Via Delhi, two legs per direction (chosen).** Four flight items on a round trip. Truthful to the real route and
   it exercises the multi-item trip path (the same path the New York → Paris → Rome demo uses), at the cost of a
   longer read-back.
3. A "Nagpur" origin bolted onto the existing Paris hub. Rejected: geographic nonsense, and it would pollute the
   existing scenarios' flight lists.

The owner picked 2.

## The data

**Skyline airports:** `NAG` (Nagpur, Asia/Kolkata), `DEL` (Delhi, Asia/Kolkata), `BKK` (Bangkok, Asia/Bangkok).

**Schedule**, every day, days 1–60, new SK4xx series (SK1/2/3xx are the existing routes, SK9xx belongs to
demo history):

| Flight | Leg | Departs (local) | Arrives (local) | Minutes | Fare | Seats |
|---|---|---|---|---|---|---|
| SK401 | NAG → DEL | 05:40 | 07:30 | 110 | ₹5,400 | 9 |
| SK403 | NAG → DEL | 12:15 | 14:05 | 110 | ₹6,200 | 6 |
| SK405 | NAG → DEL | 18:30 | 20:20 | 110 | ₹4,900 | 7 |
| SK411 | DEL → BKK | 09:35 | 15:25 | 260 | ₹21,500 | 9 |
| SK413 | DEL → BKK | 16:20 | 22:10 | 260 | ₹24,800 | 5 (2 on day 22) |
| SK415 | DEL → BKK | 23:45 | 05:35 +1 | 260 | ₹19,400 | 7 |
| SK412 | BKK → DEL | 08:10 | 11:15 | 275 | ₹22,300 | 8 |
| SK414 | BKK → DEL | 17:45 | 20:50 | 275 | ₹20,600 | 6 |
| SK402 | DEL → NAG | 14:25 | 16:15 | 110 | ₹5,600 | 9 |
| SK404 | DEL → NAG | 22:50 | 00:40 +1 | 110 | ₹5,100 | 7 |

Connections, all in Delhi: SK401→SK411 2 h 05, SK403→SK413 2 h 15, SK405→SK415 3 h 25, SK412→SK402 3 h 10,
SK414→SK404 2 h 00. SK413's day-22 seat squeeze mirrors SK105's, so the "party too large" scenario works on this
route too.

**Lumen hotels:** Bangkok — Lumen Silom (3★, ₹4,300/night, 8 rooms), Lumen Sukhumvit (4★, ₹7,200, 6),
Lumen Riverside (5★, ₹12,400, 4). Delhi — Lumen Aerocity (4★, ₹6,800, 6), for an overnight layover. *(My call: the
Delhi room is one row and makes the long-layover story bookable.)*

**Roadway cars:** Bangkok — Economy ₹2,600/day (5), Midsize ₹3,900 (4), SUV ₹6,100 (3). Nagpur — Economy ₹2,200 (5),
Midsize ₹3,100 (4), so the caller can add the cab to Nagpur airport to the same trip.

**Policies:** a Thailand sentence appended to Skyline's "Passports and visas" (30-day visa exemption for Indian
passports), to Lumen's "City tax" (Bangkok) and to Roadway's "Driving licence" (International Driving Permit). No new
topics, so the word search keeps working.

**Demo history:** `NAG → DEL`, `DEL → BKK`, `BKK → DEL`, `DEL → NAG` added to `demo_history.ROUTES`, so the console's
60-day analytics show the route alongside the others.

## What the reference call costs

One traveller, out on day 21, back on day 25, Standard fares, Lumen Sukhumvit 4 nights Flexible, Roadway Economy
4 days Flexible:

| Item | Price |
|---|---|
| SK401 Nagpur → Delhi | 5,400 |
| SK411 Delhi → Bangkok | 21,500 |
| SK412 Bangkok → Delhi | 22,300 |
| SK402 Delhi → Nagpur | 5,600 |
| Lumen Sukhumvit, 4 nights, Flexible | 28,800 |
| Roadway Economy, 4 days, Flexible | 10,400 |
| Platform service fee, 1 traveller | 999 |
| **Total** | **94,999** |

## What's left to the builder

- Test first: extend the inventory-count test (Lumen 6 → 10, Roadway 6 → 11) and add one scenario test that searches
  the four legs, the Bangkok hotel and car, prepares the trip and asserts the total above, then commits.
- Seed edits are additive rows in `seed.json` only.
- Docs: a new scenario in docs/E2E-VOICE-SCENARIOS.md, a DECISIONS.md entry, a HANDOVER.md note.
