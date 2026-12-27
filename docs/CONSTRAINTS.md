# Constraints — never do these

Read before any change. If a task would break one, stop and ask.

1. **Never derive tenant identity from caller input** (speech, DTMF, URL params, widget props). Only from job metadata
   written by the Platform API. (Hackathon build: from the dialled `To` number on a signature-checked Twilio webhook,
   or from the server-side outbound job.)
2. **Every tenant-owned table has `tenant_id` and an RLS policy.** No query path may bypass RLS except migrations and the
   platform super-admin role, which is audited.
   **Amendment (owner decision 2026-12-25):** A seller tenant may act inside a supplier tenant's context only
   through the tool gateway's supplier hop, only when the seller's own supplier list and the supplier's own grant
   both name that pair and that item kind, and every hop writes an audit row in the seller's tenant. RLS policies are
   unchanged; no query ever sees two tenants' rows. (Owner decision 2026-12-25.)
   **Note (spec 2026-12-26, Dora platform):** the platform console is the "platform super-admin" path. It reads one
   tenant per transaction (the platform, then each supplier, merged in Python; no BYPASSRLS role), only tenants named
   in the platform's own supplier list, and every request that reads a supplier writes one `platform_reads` row in
   that supplier's tenant. At hang-up the platform writes one `partner_calls` row in each supplier it touched, inside
   that supplier's own transaction (tools/suppliers.py). The two lookups that cross tenants before a tenant is known
   are single-id SECURITY DEFINER functions: `resolve_tenant(number)` and `platform_tenant()`.
   **Note (spec 2026-12-26, RBAC):** console identity (`console_users`, `console_sessions`, `console_audit`) belongs
   to the separate `console_auth` database role; `travel_app` (gateway and every tenant query) has no grant on it. A
   tenant user is pinned to the tenant of its membership row, never to anything in the URL; any other tenant answers
   404. Excerpts reach a supplier only as a copy written in that supplier's own transaction while the switch is on.
3. **Agent workers hold no tenant secrets.** Integration credentials live in Vault and are used only by the Tool gateway and
   post-call workers.
4. **No card numbers, CVV or bank details through STT/LLM/transcripts.** Payments go through a payment link or the SIP
   provider's secure DTMF capture. Transcripts and tool args are PII-redacted before storage.
5. **Never block the audio loop** on database, event bus or analytics calls. Telemetry is fire-and-forget.
6. **Published agent versions are immutable.** Changes create a new version.
7. **Write tools (book / change / cancel) must be idempotent** (idempotency key per conversation + action) and must have
   explicit spoken caller confirmation before execution.
8. **Simulations never touch real travel systems.** Tool gateway routes `simulation=true` conversations to the mock backend.
9. **Recording disclosure** must play where the tenant's jurisdiction requires consent, before recording starts.
10. **No new vendors or dependencies without asking** (current approved: LiveKit, Deepgram, AssemblyAI; LLM provider pending).
    Hackathon build (owner rule 2026-12-19: "cheapest or free option the hackathon allows"): Twilio (Voice, Media
    Streams, REST API, Voice JavaScript SDK for browser calls, approved 2026-12-22), Deepgram Voice Agent API incl.
    its managed LLM, Google Cloud Compute Engine free tier, Caddy + Let's Encrypt, `cloudflared` for local tunnels,
    FastAPI/Postgres stack. Anything that costs money still needs asking. Telegram Bot API and Gmail SMTP for
    traveller delivery approved by the owner 2026-12-26.
    **Hosting (owner approved 2026-12-27, H-042):** one e2-micro VM in `us-east1` on a 30 GB *standard* disk, apps
    under systemd (no Docker), Postgres on the same VM, Caddy for TLS, backups to Cloud Storage inside its free 5 GB.
    Budget alert at $5/month (the external IPv4 may bill ≈$3.65). Not allowed without asking: Cloud SQL, Cloud Run,
    Cloud NAT, a balanced/SSD disk, a region outside the free tier, or resizing past e2-micro (e2-small ≈$12/month
    is the agreed next step if memory runs out).
11. **Business rules change only with owner approval** and get recorded in BUSINESS.md.
12. **Hackathon history stays accurate (H-017):** commits carry their real dates, and the README's "Hackathon
    history" says what was built before **2026-12-26 14:00 IST** and what was built inside the window. The Unstop
    submission links to the `cosmicraft-submission` tag.
13. *(Retired 2026-12-27; the number is kept so later references stay valid.)*
14. **Trip data goes only to verified contacts of that customer, and transcripts only of calls that ended after the
    contact was verified** (owner decisions 2026-12-26, BUSINESS "Traveller delivery rules"). The first email to a new
    address carries only a code. Never send to an address outside `DELIVERY_ALLOWLIST` while it is set.
