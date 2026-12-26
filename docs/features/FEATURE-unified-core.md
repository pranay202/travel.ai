# FEATURE: one core, one database (PR #2 merge)

Built 2026-12-24 by Claude Opus 5.5 (`claude-opus-5-5`). Decision: DECISIONS.md H-022. Flow: FLOW.md H6/H7.

## Scope (owner request)
"Checkout PR #2, merge with the current codebase, remove redundancy and dead code, wire everything with production
level system design." Follow-up: "combine both implementations … booking reference must be generated not asked,
customer's full name should be asked not only surname … keep 1 single database … no redundancy."

## How it was found
PR #2 (`travel-core`, Likita) and the existing apps each had: a Deepgram client, a settings builder, a confirmation
guard, a mock airline, a redactor, a migration runner, a `tool_calls` table, a tenant list, and their own database.
travel-mcp's DB had no tenant_id/RLS and checked only the surname; travel-core had no new bookings, no flight search
and no customers.

## What was done
- Merged PR #2 as a merge commit (author/date kept), all 66 of its tests green before any change.
- `packages/travel-core` owns: the schema (`001` from the PR untouched, `002_unified.sql` adds customers, new-booking
  quotes, fare supplements, call-record columns, `call_turns`, `tenant_numbers` + `resolve_tenant()`), the tool gateway
  (+ `search_flights`, `prepare_booking`, `commit_booking`; full-name `find_booking`), the mock airline (generated
  references, per-key advisory lock), the Deepgram session, `calls.py` (call record), `demo_history.py`, the CLI, and
  the shared pytest plugin `testing.py`.
- `apps/voice-gateway` = Twilio edge only: webhook, stream auth, `Bridge` (Twilio ⇄ `VoiceAgentSession`), caps.
- `apps/console` (was travel-mcp) = read-only API + UI over the same DB; MCP server, ingest API, own DB code removed.
- Removed as redundant or dead: voice-gateway `agent_config.py`, `tools/` (guard, MCP client, registry), `travel/`
  (dict mock + seed), `call_log.py`; console `tools.py`, `db.py`, `ingest_api.py`, `demo_seed.py`, `sql/`; per-app
  `uv.lock`s; settings `silence_hangup_seconds`, `twilio_account_sid`, `TRAVEL_MCP_URL`, `CALL_LOG_URL`,
  `INGEST_TOKEN`; deps `mcp`, `psycopg`, `jinja2`; placeholder `voice_gateway.main()` that printed "Hello".

## Tried / changed along the way
- A first draft numbered demo flights SK5xx–SK8xx, which would have collided with seed.json's SK701/SK705 and let the
  demo cleanup delete them; moved to SK9xx, with a test that the seed flights survive.
- `tenant_numbers` first had RLS enabled but not forced, which broke the PR's "every tenant table is forced" test;
  kept the invariant and added an owner-only SELECT policy for `resolve_tenant()` instead.
- The PR's chat CLI skipped `conversation.close()` when Deepgram failed; fixed (and the same in the bridge).
- `EmailStr` would have needed `email-validator` (new dependency); used a pattern instead.
- One console test was order-dependent on rows other suites left behind; it now picks a demo call.

## Verified (2026-12-24)
- `uv run pytest -q` → 110 passed (travel-core 80 incl. 14 new in `test_booking.py`; voice-gateway 14, rewritten for
  the new bridge; console 16, rewritten for the new schema).
- `uv run ruff check .` → All checks passed; `node --check` on every console JS file → clean.
- Live smoke on a throwaway Postgres: `travel-core migrate` twice (second: nothing new), `seed --history` (1,998 calls),
  gateway `/health` 200 and unsigned webhook 403, console every page + a booked call's drawer in the browser pane with
  no console or server errors.

## Not verified / next
- A real Twilio + Deepgram call through the new bridge (needs the tunnel and credit). `flux-general-en` and the
  Anthropic/OpenAI think models in `VoiceConfig` came from the PR (checked against Deepgram docs on 2026-12-23 by the
  PR author), not re-checked here.
- Warm handoff: `request_human` has no `on_handoff` wired in the gateway yet, so it answers "no human available".
- Config is one root `.env` (H-023). A fresh checkout: `cp .env.example .env`, create an empty database, then
  `uv run travel-core migrate && uv run travel-core seed --history`. The old `pride_travels` DB is unused.
