# Execution flow

> **Built paths are H6–H15** (each heading says when). H1–H5 below are the earlier hackathon plan and F1–F4 the
> platform roadmap; where a plan differs from the code, the code and H6–H15 win. Diagrams:
> [diagrams/](diagrams/) (redrawn 2026-12-27 against the code).
> **Currently being modified:** nothing.

## Hackathon build (HACKATHON-ARCHITECTURE.md §8 layout, `apps/voice-gateway/app/…`)

### H1. Inbound call
1. Caller dials the number → Twilio → `POST /twiml/inbound` → `twiml.py` validates `X-Twilio-Signature`, looks up the
   tenant by `To` in `phone_numbers`, inserts `conversations`, returns `<Connect><Stream url=wss://…/media>` with a
   `conversation_id` parameter.
2. Twilio opens `wss://…/media` → `bridge.py` gets `start` → loads tenant → opens the Deepgram Voice Agent socket and
   sends `Settings` built by `agent_config.py` (μ-law 8 kHz in/out, prompt, functions, voice, greeting).
3. Two loops run until either side closes: Twilio `media` → Deepgram audio; Deepgram audio → Twilio `media`.
4. Deepgram `UserStartedSpeaking` → bridge sends Twilio `clear` (barge-in).
5. Deepgram `FunctionCallRequest` → `tools/*` → `travel/mock_backend` (Postgres) → `FunctionCallResponse`. Slow tools
   get an `InjectAgentMessage` filler first. Writes go `prepare_change` → caller says yes → `commit_change`.
6. `ConversationText`, tool calls, latency marks → `events.publish()` (queue) → background writer (Postgres) + SSE to
   the console. Never awaited on the audio path.
7. Twilio `stop` / hang-up → both sockets closed → conversation outcome written.

### H2. Outbound disruption call
Console "cancel flight" or Call-me page → `outreach_jobs` row (rate limits checked) → Twilio
`calls.create(url=/twiml/outbound?job=…)` → `/twiml/outbound` (signed) reads the job server-side for tenant + booking
→ same Stream TwiML → H1 steps 2–7 with the outbound greeting and the disruption context in the prompt.

### H3. Warm handoff
Agent calls `request_human(summary)` → tool layer stores the summary → Twilio `calls(sid).update(twiml=<Dial><Number
url=/twiml/whisper?…>handoff number</Number></Dial>)` → the stream ends, Twilio dials the human, the human hears
the summary via `<Say>`, then the caller is bridged.

### H5. Browser call (Voice JS SDK approved 2026-12-22; see DUAL-SUBMISSION-PLAN.md §3)
**Not built.** The browser path that exists is H13 (the traveller page talks to Deepgram directly, no Twilio).
"Talk to the agent" page → `POST /voice/token` (rate limit checked; returns a 10-minute Twilio access token for a
TwiML app, tenant fixed server-side) → Voice JS SDK `device.connect()` → Twilio requests the TwiML app's voice URL
`POST /twiml/browser` (signed) → creates the `conversations` row with `direction=browser` → same Stream TwiML → H1
steps 2–7. A server timer ends the call at the length cap. The cheapest path: no PSTN leg.

### H4. Language switch (stretch)
Nova-3 multilingual hears Spanish → prompt tells the agent to answer in Spanish → bridge sends `UpdateSpeak` with the
tenant's Spanish Aura-2 voice.

## Platform roadmap flows (ARCHITECTURE.md §8 layout)

## F1. Inbound phone call
Diagram: none for this roadmap flow; the built call (Twilio + Deepgram, Dora) is [02-inbound-call-sequence](diagrams/02-inbound-call-sequence.html).

1. Caller dials DID → SIP trunk provider → `livekit-sip` (INVITE).
2. `livekit-sip` matches inbound trunk + dispatch rule (created by `platform-api/channels.provision()`), creates room
   `call-{uuid}`, adds SIP participant, asks `livekit-server` to dispatch `agent_name=travel-agent` with metadata
   `{tenant_id, channel_id, agent_version_id}`.
3. `livekit-server` → idle worker → `agent-worker/main.py: entrypoint(ctx)`.
4. `entrypoint` → `tenancy.resolve(ctx.job.metadata)` → `admission.reserve()` (Redis) → `config.load_version()`
   (Redis cache → `platform-api GET /internal/agent-versions/{id}`).
5. `recording.start_egress()` → LiveKit Egress API.
6. `session_factory.build(version)` → `AgentSession(stt=FallbackAdapter[...], llm=..., tts=..., vad=..., turn_detection=...)`
   → `session.start(room, agent=TriageAgent(...))`.
7. Turn loop inside livekit-agents: audio → VAD → STT stream → turn detector → LLM → (tools) → TTS → audio out.
8. Tool call → `tools/*.py` → HTTP `tool-gateway POST /tools/{name}` (signed with worker identity + tenant_id) →
   connector → GDS/tenant API.
9. Session events → `telemetry.publish()` → Redis Stream `conv.events` (non-blocking).
10. Hang-up / transfer → `on_close` → publish `SessionReport` → `admission.release()`.
11. `livekit-egress` uploads audio → webhook `egress_ended` → `platform-api /webhooks/livekit` → enqueue post-call job.
12. `workers/postcall.py` → AssemblyAI async transcript → LLM analysis → WER → Postgres → tenant webhook.

## F2. Web widget call
Same as F1 from step 3. Steps 1–2 replaced by: widget → `platform-api POST /public/widget/session` (publishable key +
origin check) → token with room config containing the agent dispatch + metadata → widget joins room via WebRTC.

## F3. Simulator run (audio mode)
Diagram: retired 2026-12-26 (simulator not built; see git history).

Dashboard → `platform-api POST /simulations` → `simulator/orchestrator.py` creates run, seeds mock backend per scenario →
per scenario: create room, dispatch `travel-agent` (simulation metadata) + `sim-caller` → conversation runs → sim-caller
ends call when goal met / timeout → `judge.py` (LLM judge + assertions + metric thresholds) → `simulation_results` →
run aggregated → dashboard shows results; publish gate reads pass rate.

## F4. Dashboard conversation review
Dashboard → OIDC login → `platform-api GET /conversations?…` (RLS by tenant) → detail → signed recording URL from object
storage + turns + tool calls + analysis.

## H6. Phone call through the bridge (built; rewired 2026-12-24, H-022)
Twilio POST `/twiml/inbound` (`voice-gateway/twiml.py`: signature check → kill switch → `MAX_CONCURRENT_CALLS` →
`travel_core.db.resolve_tenant(To)` → TwiML `<Connect><Stream>` with signed `conversation_id`/`tenant_id`/`token`,
masked `caller`, `direction`, then a closing `<Say>`) → Twilio opens `wss://host/media` (`main.py`, one `Bridge` per
socket, `active_calls` +1) → `Bridge.run` (`bridge.py`): wait for `start`, `stream_auth.verify` →
`ToolGateway.start_conversation(...)` inserts the live `conversations` row → `VoiceAgentSession.start`
(`travel_core/voice/session.py`: Welcome → `build_settings(tenant)` → SettingsApplied). Then two tasks: Twilio
`media` → `session.send_audio` (dropped until ready), and `session.run()`, which sends agent audio to
`Handlers.on_audio` → Twilio `media`, `UserStartedSpeaking` → `on_barge_in` → Twilio `clear`, and answers each
`FunctionCallRequest` with `Conversation.call(name, args)` (`travel_core/tools/gateway.py`) in its own task, with a
filler line after 0.3 s. Ends on Twilio `stop`, a dropped socket, a Deepgram error, or `max_call_seconds`. Finally
`session.close()` lets an in-flight write land, then `Conversation.close(failed=...)` writes the record.

**Inside `Conversation` (travel-core):** `heard_caller`/`heard_agent` feed the consent check and `CallRecord`
(`calls.py`, redacted turns, latency from `AgentStartedSpeaking`, barge-ins). `call()` validates args against
`tools/definitions.py`, runs `_<tool>` under a 5 s timeout, and spawns an audit `tool_calls` row. Bookings:
`find_booking` (reference + first + last name; two failures lock) → reads use only the verified reference.
`search_flights` → caches offered flights → `prepare_booking` → `backend.quote_booking` → `_hold` (pending_confirmations)
→ agent reads back → caller "yes" → `commit_booking` → `_Consent.require` → `MockTravelBackend.execute` (advisory
lock on the key, re-quote, generate reference, insert booking + passengers, take seats, `travel_writes`) → result
with the new reference. Change and cancel follow the same hold/commit path. `close()`: one UPDATE of
`conversations` (intent, outcome, latency, cost, customer, booking) + `call_turns`.

## H7. Admin console (built 2026-12-24; rewired H-022; trips and reservations 2026-12-25)
Browser `GET /admin/` (sign-in since H-034, see H10; `ADMIN_PASSWORD` is gone) → `admin_static/index.html` → `js/app.js` loads
`/admin/api/workspace` (tenant name, agent, currency from the database) → reads the hash (`#/calls?outcome=booked`,
`#/calls/<id>`) → `views/<page>.js` → `util.api()` → `GET /admin/api/<page>` → `apps/console/.../admin_api.py`:
`travel_core.db.tenant_tx(pool, ADMIN_TENANT_ID)` (role `travel_app`, RLS on) → SQL over `conversations`,
`call_turns`, `tool_calls`, `pending_confirmations`, `travel_*` → JSON. Writers of that data: the voice-gateway's
`Conversation` (H6, H8) and `uv run travel-core seed [--history]` (`travel/mock.py`, `demo_history.py`). Revenue,
bookings and customers read one `_SALES` subquery: this tenant's direct flight bookings (`seller_tenant_id IS
NULL`) plus its trips (Σ item `amount_paid` + service fee unless refunded). `GET /calls/{id}` adds `trip` (items with
supplier + confirmation). `GET /reservations?kind=` lists this tenant's rows as a supplier with `sold_by`.

## H8. Booking, changing and cancelling a trip (built 2026-12-25, H-025)
Same call path as H6; the call's tenant is the **seller** (Harborline, from the dialled number). Inside
`Conversation(TripTools)` (`tools/gateway.py` + `tools/trip_tools.py`):

- **Search:** `search_flights` → `SupplierHop.suppliers("flight")` (seller's `travel_suppliers`, seller tx) → for each
  supplier `SupplierHop.call(supplier, "flight", "search", "search_flights", ...)` → `MockTravelBackend.search_flights
  (supplier, ..., seller=harborline)`: first `stays.check_grant` reads the supplier's `partner_grants` in the
  supplier's tx → rows → offered flights remembered with their supplier. `search_hotels` / `search_cars` → the same
  hop to `MockStaysMixin.search_hotels/search_cars` + `rate_plans` → offers remembered by `offer_id`. Every hop
  spawns a `supplier_calls` audit insert in the seller's tenant (fire-and-forget).
- **Prepare:** `prepare_trip` → unknown `flight_id` / `offer_id` → `offer_not_offered` → per item a hop `quote_booking`
  (email dropped) / `quote_item` → service fee from `TripStore.service_fee_per_traveller` (0 when adding to a
  verified trip) → trip reference reserved (`TripStore.new_reference`) → `_hold("book", {"trip": …})` → itemised
  read-back with fee and total.
- **Commit:** "yes" → `commit_booking` → `_commit` sees `"trip"` → `_commit_trip`: `trip_for_key` (retry after
  success) → for each item hop `execute` / `execute_item` with key `{conv}:{confirmation}:{n}` and
  `seller_reference` → on a supplier refusal (`TravelError`): hop `void_booking` / `void_item` on the items already
  made, raise naming the item, `_retire` the quote; other failures void nothing (retry resumes) → `TripStore
  .create_trip` (or `add_items`) in the seller tx → `_committed` (pending row + `conversations.booking_reference`).
- **Verify:** `find_booking` → `TripStore.get_trip(seller, ref)` first (any traveller's full name), else the
  tenant's own direct booking. A supplier confirmation is in no seller row, so it never verifies.
- **Change / cancel:** flight tools with `item` → `_flight_target` → hop `get_booking` → `_flight_call` routes
  `search_alternatives` / `quote_change` / `quote_cancel` through the hop. `prepare_hotel_change` /
  `prepare_car_change` → hop `get_reservation` + `quote_item_change`. `prepare_cancellation` with an item → one
  supplier quote; without → every open item (refuses if any item refuses) + service fee back only if an airline
  cancelled a flight. Held as `{"trip_item": …}` / `{"trip_cancel": …}` → `_commit_trip_change` → hop executes →
  `TripStore.update_item` (amount_paid net) / `refund_service_fee`.

## H9. Dora's call end and the platform console (built 2026-12-26, H-029…H-033)

Call end (fire-and-forget after the call; CONSTRAINTS #5):
1. `voice-gateway bridge` / `travel-core chat` → `Conversation.close()` (tools/gateway.py)
2. → `UPDATE conversations … RETURNING started_at, ended_at` (platform tenant) + `call_turns`
3. → `_write_partner_calls`: trip items + travellers from the platform's own rows (`TripStore.get_trip`),
   `billing.minute_shares(duration, suppliers written to)`
4. → `SupplierHop.write_partner_calls` → one `INSERT … ON CONFLICT` into `partner_calls` per supplier, each inside
   `tenant_tx(supplier)`; failures are logged, never raised.

Console request:
1. browser `#/p/<page>` or `#/t/<tenant>/<page>?from=…&to=…&page=…` → `app.js` render → view → `list.js` /
   `util.api` (adds from/to)
2. → FastAPI `platform_api` / `tenant_api` (deps: `period`, `page`, `reader`, `supplier_id` → 404 unless the platform's
   own supplier list names it)
3. → `Reader.tx(tenant)` → `tenant_tx` (+ one `platform_reads` row per supplier per request) → SQL in one tenant
4. platform overview / tenants → `money.platform_pnl` (platform rows) + `money.supplier_pnl` per supplier
   (its reservations + partner_calls) → `money.average` → JSON in rupees.

## H10. Console sign-in and access checks (built 2026-12-26, H-034)
1. `index.html` starts as `body[data-auth="pending"]` → `js/app.js boot()` → `GET /admin/api/auth/me`
   (`auth.me` → `principal` → `access.session_principal(cookie)`, as role `console_auth`) → 401: `showLogin()`
   (`data-auth="out"`, only the form shows) | 200: `start(me)`.
2. Form submit → `POST /admin/api/auth/login` with `X-Console: 1` → `auth.csrf` → per-address limiter → `access.login`
   (`_refusal` decides and commits the failure counter / lock / audit first, then a new session row with the token's
   SHA-256) → `Set-Cookie: tv_session` (HttpOnly, SameSite=Strict, Path=/admin) → `start(me)`.
3. `start` → `GET /workspace` (a tenant user gets only its own entry) → `setWorkspace` → `render()`. `parseHash` pins a
   tenant user to `#/t/<own>/…` (any other route is rewritten to its overview); `pollStatus` runs only for a platform
   admin.
4. Every API call → `Depends(principal)` (401) → `/platform/*`: `require_platform` (403) → `/tenant/{id}/*`:
   `supplier_id` (404 unless in `Reader.suppliers()`, which for a tenant user is only its own tenant) → `Reader.tx`
   (404 again for any other tenant; `platform_reads` row with `actor` only for a platform admin reading a supplier).
5. `util.api` sees a 401 → `tv:signed-out` event → `showLogin` (drops the drawer, aborts requests, empties the view).
   Sign out → `POST /auth/logout` → `access.revoke` (session row revoked, audit) → `showLogin`.
6. Sharing page (`views/platform.js sharing`) → `GET /platform/sharing` → switch → `util.apiPut` (`X-Console: 1`) →
   `PUT /platform/sharing/{id}` → `partner_settings` upsert (platform tx) → off: `UPDATE partner_calls SET excerpt =
   NULL` in the supplier's tx → `console_audit` → toast with the purged count.

## H11. Traveller contacts → outbox → courier (built 2026-12-26, H-036)
1. On the call: `save_contact` (`Conversation._save_contact`: needs `_customer_id`; `contacts.normalize_email/phone`;
   spelled back) → `_hold("contact", …customer_id)` → caller "yes" → `commit_contact` → `_Consent.require` →
   `_commit_contact_payload` (customer must still match) → `delivery.save` (pending rows, a `verify_code` message,
   `contact_added` notices) + the call row's `customer_id` / `booking_reference`.
2. `confirm_contact_code` → `delivery.confirm_code` (live codes of this customer, 5 tries) → verified → `trip_summary`
   message + `issue_telegram_links` (a `telegram_link` email per pending Telegram contact, when `TELEGRAM_BOT_USERNAME`
   is set).
3. Hang-up: `Conversation.close()` → call record → `_write_partner_calls` → `delivery.after_call` (a
   `call_transcript` per contact verified before `ended_at`, plus `trip_summary` after a write; dedupe keys).
4. Courier (`voice_gateway.main` lifespan via `courier.from_env`, or `travel-core courier`): `_outbox_loop` →
   `send_due` → `store.claim_due` (lease, SKIP LOCKED) → `check_scope` + allowlist → `SmtpSender.send` (worker
   thread) or `TelegramApi.send` → `mark_sent` (body scrubbed) | `mark_failed` (backoff, `failed` after 5) |
   `mark_suppressed`.
5. `_telegram_loop` → `getUpdates` long poll → `handle_update` (private chats only): `/start <token>` →
   `store.link_chat` (burns the token) → `trip_summary` for the call's trip → "Connected"; anything invalid → one
   generic line; `/stop` → `revoke_chat`.

## H12. Excerpts at hang-up (built 2026-12-26, H-035)
`SupplierHop.call` records `touched_at[supplier]` (ms from call start) → `Conversation.close()` →
`_write_partner_calls` → per supplier: switch on in `partner_settings`? → `calls.excerpt_for(turns, hops_at,
contact_offsets)` (caller turn before + agent turn after each hop, skip turns near contact tools or masked, 12 × 300
cap) → the hop writes the supplier's `partner_calls` row (with `excerpt`) in the supplier's own tx →
`tenant_api.calls` selects `excerpt` only while `Reader.shares_excerpts` is true → tenant Calls drawer
(`views/tenant.js excerptBlock`, escaped through `html```).

## H13. "Talk to Dora" web page (built 2026-12-26, H-038)
1. `GET /` → `traveller_web/main.py index()` → `static/index.html` + `js/app.js`. Start button → `start()` → `Speaker`,
   (voice) `Mic.start()` → WebSocket `/talk`.
2. `main.talk()`: `_same_origin()` → `Limits.refusal()` (kill switch, key, concurrency, hourly) → `Talk.run()`.
3. `Talk.run()` → `ToolGateway.start_conversation(platform, "browser")` → `VoiceAgentSession.start()` → `ready`.
4. Microphone → `mic-worklet.js` → binary frames → `session.send_audio`. Typed text or a card button → `sendText()` →
   `{"type":"text"}` → `session.send_text` (`InjectUserMessage`).
5. Deepgram audio → `Handlers.on_audio` → binary frames → `Speaker.play()`; barge-in → `interrupt` → `Speaker.stop()`.
6. Tool call → `_Watched.call()` → `Conversation.call()` (H8, unchanged) → `cards.card_for()` → `card` → `showCard()`.
7. End button, closed tab, time cap or Deepgram error → `_converse()` closes the session (a write in flight lands) →
   `Conversation.close()` → the call shows in the console (H9).

## H14. Traveller sign-in and the booking email (built 2026-12-26, H-039, H-040)
1. Email form → `POST /api/auth/code` → `account.send_code()` (`DELIVERY_ALLOWLIST` if set — empty since 2026-12-27, so anyone; limits) → `travellers.request_code()` → SMTP.
2. Code form → `POST /api/auth/verify` → `travellers.verify_code()` → `_check_code()` → `_provide_customer()` → cookie
   `tv_traveller`. First time: `POST /api/me/name` → `travellers.set_name()` → customer + verified contact.
3. `/talk` → `account.current()` → `Talk(account, trips)` → `start_conversation(customer_ids=…)`; the prompt names the
   traveller and lists their trips.
4. `commit_booking` → `_commit_trip_result()` → `delivery.email_trip(booked=True)` → `traveller_messages`
   (`booking_confirmation`) → `Courier.send_due()` in the traveller app or voice-gateway → SMTP.
5. On a call with no verified email: `save_contact` → yes → `commit_contact` (code email) → `confirm_contact_code` →
   `store.confirm_code(just_booked=True)` → the same confirmation.
6. Dashboard: `/admin/api/platform/bookings` (channel, email status), `/customers` (web account), and the call and
   customer drawers (`messages`, `account`).

## H15. A request on the hosted VM (live since 2026-12-27, H-042, H-043)
1. Browser or Twilio → `https://{dora|console|voice}.<ip>.sslip.io` → Caddy (`infra/Caddyfile`, TLS from Let's Encrypt).
2. Caddy → `127.0.0.1:8020` (`travel-traveller`), `:8765` (`travel-console`) or `:8010` (`travel-voice-gateway`,
   incl. `wss /media`); each is a systemd unit running `/opt/travel-voice/current` with `shared/.env`.
3. Each app → Postgres 18 on the same VM (localhost). Deploy: `infra/deploy.sh` (`git archive` → `releases/<sha>` →
   `uv sync` → `travel-core migrate` → switch `current` → restart → `/health`).
