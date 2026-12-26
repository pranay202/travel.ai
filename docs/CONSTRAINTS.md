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
11. **Business rules change only with owner approval** and get recorded in BUSINESS.md.
12. **Dual-hackathon rules (DUAL-SUBMISSION-PLAN.md §2, reframed 2026-12-22 by owner, H-017):** code **may be
    prebuilt before the Cosmicraft window**, but only openly: every commit carries its real author date (no backdating,
    no replaying finished work as if written in the window, no squashing to hide history), and the README's "Hackathon
    history" says what existed before **2026-12-26 14:00 IST** and what was built inside the window. Ask the Cosmicraft
    organisers on Discord whether prior code is allowed and follow their answer over this note. The Unstop submission
    links to the `cosmicraft-submission` tag; the public deployment stays on that tag until Cosmicraft results are out;
    nothing from a person outside the Devpost team goes into the Twilio submission.
13. **No AI attribution in git history or PRs (owner rule 2026-12-22).** Commits carry no `Co-Authored-By: Claude …`
    (or any AI) trailer, and PR descriptions carry no "Generated with Claude Code" line, so only human team members
    appear as GitHub contributors. Which model reasoned through a change is still recorded, but only inside the docs
    (DECISIONS.md, BUG/FEATURE files, HANDOVER session notes).
14. **Trip data goes only to verified contacts of that customer, and transcripts only of calls that ended after the
    contact was verified** (owner decisions 2026-12-26, BUSINESS "Traveller delivery rules"). The first email to a new
    address carries only a code. Never send to an address outside `DELIVERY_ALLOWLIST` while it is set.
