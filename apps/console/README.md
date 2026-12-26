# console

Admin console for travel.voice.ai: a read-only JSON API (`/admin/api/*`) and a static vanilla-JS UI (`/admin/`)
over the one Postgres database that the voice-gateway writes. Schema and demo data belong to
`packages/travel-core`.

    cp .env.example .env              # at the repo root: DATABASE_URL, ADMIN_TENANT_ID, ADMIN_PASSWORD
    uv run travel-core migrate        # once per database (from the repo root)
    uv run travel-core seed --history # demo tenants + 60 days of demo calls
    uv run console                    # http://127.0.0.1:8765/admin/

Every query runs as the `travel_app` role with `app.tenant_id` set, so row-level security limits the console to
`ADMIN_TENANT_ID`.
