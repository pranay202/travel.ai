# Cosmicraft build phases

Derived from DUAL-SUBMISSION-PLAN §5 (the 30-hour schedule), regrouped so each phase ends in something testable and is
one commit (or a few). Prebuilt openly before the window per H-017. Status updated as phases land.

| # | Phase | Done when | Status |
|---|---|---|---|
| 1 | Scaffold `apps/voice-gateway` (uv, FastAPI, config with kill switch and caps) | `/health` returns ok; pytest runs | done 2026-12-22 |
| 2 | Mock backend, seed data, tools, confirmation guard | Unit tests: write needs prepare then commit, commit idempotent, bound to conversation | done 2026-12-22 |
| 3 | Twilio webhook: signature check, tenant from `To`, `<Connect><Stream>`, kill switch | Tests for 403 on bad signature, tenant ignores caller input | done 2026-12-22 |
| 4 | Bridge: Twilio Media Streams <-> Deepgram Voice Agent, barge-in `clear`, tool dispatch off the audio loop | Replay test from recorded Twilio/Deepgram messages; one real call from a tunnel | code done 2026-12-22 (replay tests pass); real call needs owner's Twilio + Deepgram keys |
| 5 | `agent_config` + prompts: Settings payload, function schemas generated from the tool registry | Payload test; agent says the read-back and waits for "yes" | next (minimal Settings already exists from phase 4) |
| 6 | Browser call: Twilio Voice JS SDK, token endpoint with rate check, "Talk to the agent" page | Call connects from a browser through the tunnel | done differently 2026-12-26: `apps/traveller` talks to Deepgram without Twilio (H-038); the Voice JS SDK version is not built |
| 7 | Events + Postgres: migrations with `tenant_id` + RLS, `events.py` queue, SSE | RLS test: tenant A cannot read tenant B rows | partial 2026-12-24: call records reach Postgres at call start/end (H-021); no SSE, RLS policies exist but untested under a limited role |
| 8 | Console UI: call card, transcript, tool timeline, booking card that changes on commit | Live demo flow visible end to end (UI/UX is 25% of the score) | admin console built 2026-12-24 on demo data; since H-022 it reads the one travel-core database (`apps/console`) (`/admin/` on travel-mcp, FEATURE-admin-console.md); live updates wait on phase 7 |
| 9 | Outbound disruption call: "Cancel flight" -> `outreach_jobs` -> `calls.create`, allowlist, `time_limit` | Phone rings, agent opens with the cancellation | |
| 10 | Hardening: caps, silence hangup, failure lines (§5.5), Dockerfile/compose/Caddy, deploy to VM | Public HTTPS link works; kill switch verified | |
| 11 | README (problem, solution, implementation, Hackathon history), diagram, video script | Submission checklist in CHECKLIST.md passes | |

Cut first if behind: outbound to a phone, booking-card animation, console filters.
