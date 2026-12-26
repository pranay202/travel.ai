# FEATURE: admin console (`/admin/` on `apps/console`, formerly travel-mcp)

Built 2026-12-23/24 by Claude Opus 5.5 (`claude-opus-5-5`). BUILD-PHASES phase 8 (console UI), first cut.

## Scope (owner request)
"Admin management dashboard for our travel voice agent with clear branding, where all the analytics, calls, customers
and bookings and more are visible." Added beyond the ask: flights inventory, Aria performance (latency, tools, intent ×
outcome), write-action audit, system health, CSV export, light/dark theme, deep links.

## What exists (rewired 2026-12-24, H-022; see FEATURE-unified-core.md)
- **Schema:** none of its own any more. It reads travel-core's one database (`packages/travel-core/.../migrations`):
  `conversations` (the call record), `call_turns`, `tool_calls`, `pending_confirmations`, `travel_*`.
- **Demo data:** `uv run travel-core seed --history` (`travel_core/demo_history.py`): 60 days, ~2k calls on Skyline,
  marked `source='demo'`, `@demo.example` customers, flights `SK900–SK999`; rerunning clears the old demo rows first.
- **API** `admin_api.py` (router at `/admin/api`): workspace, overview, calls (+ detail), customers (+ detail),
  bookings, flights, agent, actions, system. Read-only, asyncpg through `tenant_tx` (RLS as `travel_app`). Money is in
  the tenant's currency; tenant, agent, voice and models come from the database and travel-core code, not a copy.
- **UI** `admin_static/`: vanilla ES modules, no build, no chart library. Hash routes, drawers for call and customer.
  Brand: "travel.voice.ai" wordmark + waveform-and-departure mark, deep teal + boarding-pass orange, Instrument Sans /
  JetBrains Mono. Workspace name, agent name and currency are loaded at boot from `/admin/api/workspace`.

## Path
Browser → `GET /admin/` (index.html) → `js/app.js` (loads workspace, then routes) → `views/*.js` →
`GET /admin/api/*` → `admin_api.py` → `tenant_tx` → Postgres. See FLOW.md H7.

## Tried / changed along the way
- First seed gave 32 s average calls; added per-turn pauses and tool waits (now ~1 min) and a latency trend.
- Tool steps rendered after the agent's reply; fixed the offset to sit after the caller turn.
- "Booking not found" was counted as a get_booking error (27 %); now only failed calls count.
- `.menu-btn { display:none }` lost to `.btn` in the cascade; fixed with `.btn.menu-btn`.
- First reseed attempt hit a Postgres error ("see server log"), second run passed; cause not confirmed (likely a
  concurrent write from the running services). Re-run if it happens.
- Headless Chrome cannot reach localhost from the Claude sandbox, so the taste-skill checker scripts were not run.

## Verified
- `cd apps/travel-mcp && uv run pytest -q` → 14 passed (3 tool tests + 11 admin API tests incl. password gate).
- `cd apps/voice-gateway && uv run pytest -q` → 28 passed.
- Browser pane, 1440×900 light: every page rendered and read; call drawer with transcript, tools and booking.
  1024 dark: overview checked. 375 px: no page-level horizontal overflow on overview/calls/system, sidebar becomes a
  drawer (DOM measurement only; pane was hidden, so phone layout not seen as an image).

## Live calls (H-021, replaced by H-022)
The voice-gateway's travel-core `Conversation` inserts the call row at stream start (shows as live) and fills it in
at hang-up: turns, tool steps, latency, intent, outcome, cost, customer and booking. The HTTP ingest hop
(`call_log.py`, `ingest_api.py`) is gone. Verified by `apps/voice-gateway/tests/test_bridge.py` (fake Twilio + fake
Deepgram + real Postgres) and `packages/travel-core/tests/test_booking.py`; console read-back by
`apps/console/tests/test_admin_api.py` and a browser pass on 2026-12-24 (all pages, call drawer, no console errors).
Not yet verified on a real Twilio call.

## Not done / next
- Live transcript while the call runs (SSE), listen-in, agent config editing, simulator views (ARCHITECTURE §3.6).
- Tenant switcher in the UI (today: `ADMIN_TENANT_ID`).
- Google Fonts is loaded from Google (CONSTRAINTS #10 check pending with owner); system fonts are the fallback.
