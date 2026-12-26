# travel.voice.ai: one project, two hackathons

> Status: **proposed** (2026-12-22). Authored by Claude Opus 5.5 (`claude-opus-5-5`).
> Covers how this one codebase is entered in the **Cosmicraft Labs AI Agent Hackathon 2026** (Unstop, 26–27 Dec) and
> the **Twilio Voice AI Hackathon** (Devpost, submit by 25 Jan) without breaking either event's rules, and how the
> Twilio balance (**$85**) is spent. Architecture stays in [HACKATHON-ARCHITECTURE.md](HACKATHON-ARCHITECTURE.md);
> decisions are H-011… in [DECISIONS.md](DECISIONS.md).

## 1. What each event requires (read 2026-12-22)

Sources: the Unstop listing for the Cosmicraft hackathon (Details, Stages, FAQs: no FAQs yet) and the Twilio Official
Rules on twilio.devpost.com/rules. Neither event forbids entering the same project elsewhere.

| | Cosmicraft Labs AI Agent Hackathon | Twilio Voice AI Hackathon |
|---|---|---|
| When | Register by **25 Dec 23:59 IST**. Quiz **26 Dec 13:00–14:00 IST**. Build **26 Dec 14:00 → 27 Dec 20:00 IST (30 h)**. | Submit by **25 Jan 17:00 PT = 26 Jan 06:30 IST**. Judges test **4–16 Feb**. |
| Team | 1–4. Already registered as **"Neuro Surgeons" (2/4)**. Discord join is **mandatory**. | Individuals, teams (one Representative submits), or organisations. |
| Theme | Open innovation: an AI agent for an *overlooked* real-world problem; decisions, tools/APIs, multi-step autonomy. | Real-time voice agent on Twilio (Media Streams allowed). Track 1: an agent that does real work. |
| New work? | "30 hours to build, test and deploy." No explicit rule on prior work, but judges score **originality**, and Day 1 lists "problem identification and solution planning". | New, or significantly changed after **1 Dec 2026**. |
| Ownership | Nothing stated. | Must be the entrant's/team's **original work, solely owned**, nobody else holding any right in it. Open source allowed if licences are followed and you build on top. |
| Submit | Public GitHub repo + README (problem, solution, implementation), **working public deployment link**, demo video **≤ 3 min**, all through Unstop. | Public repo with an OSS licence shown in the About section; text description; YouTube video **< 3 min** showing it working, no copyrighted music; the phone number; optional architecture diagram. |
| Judges use it | Through the deployment link ("all links publicly accessible"). | Call the number or trigger an outbound call; must stay **free and unrestricted for judges until 16 Feb** (login credentials allowed in testing instructions). |
| Scoring | Quiz 10% · Idea, Development & Feasibility **40%** · **UI/UX 25%** · Deployment & Implementation 15% · Explanation & Presentation 10%. | Technological Implementation · Design · Potential Impact · Innovation, equally weighted, after a pass/fail check that Twilio is really used. |

## 2. Compliance rules we follow (the "don't get disqualified" list)

1. **No application code before 26 Dec 14:00 IST.** Everything in the repo before then is design docs, written
   19–22 Dec, and the README says so. Code, infra files (Dockerfile, compose, Caddyfile) and UI code are all written
   inside the 30-hour window. Allowed before the window: accounts, buying the number, creating the VM, reading vendor
   docs and reference apps, the video script and the demo scenario. (CONSTRAINTS #12.)
2. **One repo, two marked points in time.** Tag `cosmicraft-start` on the first commit of the window and
   `cosmicraft-submission` on the commit submitted at the deadline. The Unstop submission links to the **tag**
   (`/tree/cosmicraft-submission`), so commits after 27 Dec can't look like late work. Devpost links to `main`.
3. **README "Hackathon history" section**: docs 19–22 Dec → Cosmicraft build 26–27 Dec (tag) → Twilio extension
   28 Dec–24 Jan, with a list of what was added after the Cosmicraft tag. This covers Twilio's "explain how the
   project changed" and Cosmicraft's originality check in one place.
4. **Freeze the public deployment** at the Cosmicraft tag until Cosmicraft results are out (ask the organisers on
   Discord for the results date). Twilio work during that time runs locally through the `cloudflared` tunnel. After
   results, the VM moves to `main`.
5. **Team and ownership.** Twilio requires the work to be solely owned by the entrant or team. **LR codes (owner,
   2026-12-22), so LR joins the Devpost team.** Both register for the Twilio hackathon on Devpost and accept its
   rules; LR is added to the Devpost project before submitting; one of you is the Representative who submits. Agree
   the prize split in writing (a chat message is enough) before 25 Jan. LR commits under their own GitHub account,
   so the history shows who wrote what. Anyone else who helps later must join the team too, or their work stays out.
6. **Third-party code.** Use the Deepgram/Twilio reference apps as references, not as the base. Credit them in the
   README. Every dependency stays licence-compatible with MIT.
7. **Two separate videos.** Cosmicraft (by 27 Dec 20:00 IST): the agent's multi-step autonomy and the UI. Twilio
   (January): live call in the first 10–15 s and the Twilio pieces (Media Streams, barge-in, REST outbound, handoff).
   Royalty-free audio only, on YouTube, public.
8. **Judge access is free for both**: a public "Talk to the agent" page in the browser for Cosmicraft; for Twilio,
   the phone number, plus the outbound trigger behind a password given in the testing instructions.

## 3. The change that saves the most credit: talk to the agent in the browser

Add the **Twilio Voice JavaScript SDK** (approved by the owner 2026-12-22, H-013). A browser call
reaches the same TwiML app, the same `<Connect><Stream>` and the same Deepgram bridge as a phone call, so nothing
downstream changes. It is still a Twilio voice product, which Twilio's Stage One check counts.

| Path | Twilio cost per minute (unconfirmed, check the console) | Use it for |
|---|---|---|
| Browser (Voice SDK "Client" leg) | ≈ $0.004 + Media Streams | **All development testing**, the Cosmicraft deployment link, Twilio judges who prefer a browser |
| Outbound to an Indian mobile | ≈ $0.0496 + Media Streams | Testing the disruption call and recording both videos |
| Inbound to the US number | ≈ $0.0085 + Media Streams | Twilio judges dialling |
| Outbound to a US mobile | ≈ $0.014 + Media Streams | Twilio judges using "Call me" |

It also fixes a real problem: Cosmicraft judges are probably in India, and dialling a US number costs them
international rates. A button on the deployment link costs them nothing.

## 4. Twilio credit plan ($85 balance)

Deepgram usage is separate (the $200 signup credit, ≈ $0.075/min, so about 2,600 agent minutes).

| Item | Assumption | Estimate |
|---|---|---|
| US phone number | $1.15/month, Dec → Feb | $3.50 |
| Development calls in the browser | 400 min × ≈ $0.008 | $3.20 |
| PSTN tests and both videos (outbound to own Indian mobile) | 60 min × ≈ $0.054 | $3.25 |
| Cosmicraft judging (browser) | 100 min | $0.80 |
| Twilio judging (inbound and outbound, mostly US) | 250 min × ≈ $0.02 | $5.00 |
| Handoff legs to the human phone (if it's an Indian mobile) | 30 min × ≈ $0.054 | $1.60 |
| **Expected total** | | **≈ $17** |

So $85 is plenty, with about $65 left over. The real risk isn't normal use but **abuse of a public call button**
(toll fraud, someone looping calls). Guards, all in code or console settings:

- **Geo permissions:** allow outbound only to the US, Canada and India; add judge countries in February if asked.
- **Usage triggers** (email): $10, $25, $40. Check the Deepgram usage page weekly.
- **Hard limits in code:** maximum call length 5 min for Cosmicraft and 8 min for Twilio (`time_limit` on
  `calls.create`, and a server timer for browser calls); hang up after 20 s of silence; at most 2 calls at once;
  per-IP and per-number daily caps; Voice SDK access tokens last 10 minutes and are issued only after the rate check.
- **Outbound "Call me":** during Cosmicraft, only to an allowlist (own and teammate numbers); judges use the browser.
  For Twilio judging, open behind the console password with the caps above.
- **Kill switch:** `CALLS_ENABLED=false` in `.env` and restart rejects new calls in seconds.
- **No paid minutes for logic tests:** tools, confirmation guard and tenant resolution have unit tests; the bridge has
  replay tests from recorded Twilio/Deepgram messages.
- **Keep ≥ $30 on 4 Feb.** If part of the $85 is the hackathon promo code, that part **expires 25 Jan**, before
  judging. Check Billing for how much is promo credit (open question 3).

## 5. Cosmicraft: what fits in 30 hours

The pitch for the "overlooked problem" theme: when a flight is cancelled, airlines send a text or a push message
people miss, then everyone calls the same jammed phone line. Our agent **notices the cancellation, works out the best
rebooking options, phones the traveller, talks it through and rebooks after a spoken yes**, a multi-step task done on
its own, using tools and an external system.

**In (the slice of HACKATHON-ARCHITECTURE.md that the 30 hours can hold):**

- Twilio Media Streams ↔ Deepgram Voice Agent bridge with barge-in (`clear`).
- Browser call (Voice SDK) and outbound call to a phone, one tenant persona.
- Tools: `find_booking`, `get_flight_status`, `search_rebooking_options`, `prepare_change`, `commit_change`
  (confirmation guard, idempotent), on the mock backend with seed data.
- "Cancel flight" on the console starts the outbound disruption call.
- Live console (**UI/UX is 25%**): call card, live transcript, tool-call timeline, booking card that changes when the
  rebooking commits. Postgres with `tenant_id` + RLS from the first migration (CONSTRAINTS #2).
- Deployed on the GCP VM with TLS; README with problem, solution, implementation and the architecture diagram.

**Left for the Twilio phase:** warm handoff with whisper, inbound PSTN hotline polish (verification, DTMF fallback,
policy questions), second tenant, latency view, Spanish, full failure paths, CI.

**Schedule (IST), two people. Person A = backend/voice, Person B = UI/README/video:**

| Hours | Clock | Person A | Person B |
|---|---|---|---|
| 0–2 | Sat 14:00–16:00 | Scaffold repo, compose, Caddy; deploy a hello page to the VM (deploy first, not last) | Console layout and design tokens |
| 2–8 | 16:00–22:00 | Bridge + browser call working end to end on the VM | Talk-to-agent page, SSE wiring to a stub event feed |
| 8–13 | 22:00–03:00 | Tools, mock backend, confirmation guard | Transcript, tool timeline, booking card |
| 13–18 | 03:00–08:00 | **Sleep** (both; a tired 30-hour build breaks in the demo) | |
| 18–24 | Sun 08:00–14:00 | Outbound disruption call, events → console | Polish, empty and error states, mobile width |
| 24–27 | 14:00–17:00 | Caps, kill switch, failure lines, freeze features | README, architecture diagram, video script |
| 27–29 | 17:00–19:00 | Record the video together; tag `cosmicraft-submission`; submit | |
| 29–30 | 19:00–20:00 | Buffer. Don't build here. | |

Never cut: a real rebooking with read-back and "yes", barge-in, the public deployment link.
Cut first if behind: outbound to a phone (keep the browser call) → booking card animation → console filters.

## 6. Twilio: from the Cosmicraft tag to submission

Replaces the 5-week table in HACKATHON-ARCHITECTURE.md §9.

| When | Goal | Done when |
|---|---|---|
| 28 Dec–3 Jan | Harden what exists | Unit and replay tests in CI; failure paths from §5.5; barge-in and filler timing tuned; local dev through the tunnel (deployment frozen) |
| 4–10 Jan | Twilio headline pieces | Inbound PSTN hotline (verify → status → change), DTMF fallback, warm handoff with whisper |
| 11–17 Jan | Proof and polish | Per-turn latency on the console, second tenant, abuse limits opened for judges, VM moved to `main` |
| 18–24 Jan | Ship | Twilio video, Devpost text, README "Hackathon history", testing instructions with the console password; **submit 24 Jan** (a day before the 26 Jan 06:30 IST deadline) |
| 4–16 Feb | Keep it alive | Uptime check, balance ≥ $30, nothing deployed during judging except fixes |

## 7. Before the window (today → 26 Dec 13:00 IST)

- [ ] Join the Cosmicraft Discord (mandatory) and check the team is complete on Unstop (deadline 25 Dec 23:59 IST).
- [ ] Twilio: confirm the account is upgraded, check how much of the $85 is promo credit, buy one US local number,
      set geo permissions and usage triggers. (The promo code can only be requested until 22 Jan; codes aren't sent
      out 23 Dec–4 Jan.)
- [ ] Deepgram account and API key; note the credit balance.
- [ ] GCP e2-micro VM in a US-East region with a static IP and a $1 budget alert. No app files on it yet.
- [ ] Read the Deepgram Voice Agent + Twilio reference app and the Voice JS SDK quickstart (read only).
- [ ] Agree the A/B split with the teammate, write the demo scenario and the video script outline.
- [ ] LR registers for the Twilio hackathon on Devpost; agree who is Representative and the prize split.
- [ ] Add LR as a collaborator on the GitHub repo.

## 8. Open questions for the owner

1. ~~Is LR contributing?~~ **Answered 2026-12-22: yes, LR codes** → LR joins the Devpost team (§2.5).
2. ~~Approve the Twilio Voice JavaScript SDK?~~ **Approved 2026-12-22** (H-013, CONSTRAINTS #10).
3. **How much of the $85 is promo credit** that expires 25 Jan?
4. **Human handoff phone** for judging (still open from HACKATHON-ARCHITECTURE.md §10).
