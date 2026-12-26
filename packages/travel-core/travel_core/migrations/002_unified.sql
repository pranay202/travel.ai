-- One database for the whole product (DECISIONS H-022).
--
-- Folds in what used to live in apps/travel-mcp's separate `pride_travels` database: customers and new bookings
-- (with a reference the system generates), plus the console's call records (calls, call_turns, tool_calls), which
-- now extend 001's `conversations` and `tool_calls` instead of duplicating them. Every tenant-owned table keeps
-- tenant_id and the same RLS policy as 001 (CONSTRAINTS #2).

-- Customers: the person who booked and is on the phone. Travellers stay per booking in travel_passengers.
CREATE TABLE travel_customers (
    tenant_id   text NOT NULL REFERENCES tenants,
    customer_id uuid NOT NULL DEFAULT gen_random_uuid(),
    first_name  text NOT NULL,
    last_name   text NOT NULL,
    email       text,
    phone       text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, customer_id)
);
CREATE UNIQUE INDEX travel_customers_email ON travel_customers (tenant_id, lower(email)) WHERE email IS NOT NULL;

ALTER TABLE travel_bookings
    ADD COLUMN customer_id uuid,
    ADD COLUMN created_at  timestamptz NOT NULL DEFAULT now(),
    ADD FOREIGN KEY (tenant_id, customer_id) REFERENCES travel_customers;
CREATE INDEX travel_bookings_customer ON travel_bookings (tenant_id, customer_id);

-- Added to the flight's base fare, per passenger, when a new booking is made in this fare class.
ALTER TABLE travel_fare_rules ADD COLUMN supplement integer NOT NULL DEFAULT 0 CHECK (supplement >= 0);

ALTER TABLE pending_confirmations
    DROP CONSTRAINT pending_confirmations_action_check,
    ADD CONSTRAINT pending_confirmations_action_check CHECK (action IN ('book', 'change', 'cancel')),
    ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();

-- A conversation is also the console's call record. Live rows have ended_at NULL; close() fills the rest.
UPDATE conversations SET outcome = 'answered' WHERE outcome = 'info';
ALTER TABLE conversations
    DROP CONSTRAINT conversations_outcome_check,
    ADD CONSTRAINT conversations_outcome_check
        CHECK (outcome IN ('booked', 'changed', 'cancelled', 'answered', 'transferred', 'abandoned', 'failed')),
    ADD COLUMN call_sid          text,
    ADD COLUMN caller_masked     text,           -- e.g. "+15 ••••• 22674"; never the full number
    ADD COLUMN customer_id       uuid,           -- no FK: a demo reset may remove the customer, the record stays
    ADD COLUMN booking_reference text,           -- booking verified, made or changed on this call
    ADD COLUMN intent            text CHECK (intent IN ('new_booking', 'change', 'cancel', 'status', 'policy', 'other')),
    ADD COLUMN ended_at          timestamptz,
    ADD COLUMN latency_p50_ms    integer,        -- end of caller speech -> first agent audio
    ADD COLUMN latency_p95_ms    integer,
    ADD COLUMN barge_ins         integer NOT NULL DEFAULT 0,
    ADD COLUMN cost_usd          numeric(8, 4),  -- Twilio + Deepgram estimate
    ADD COLUMN sentiment         smallint CHECK (sentiment BETWEEN -1 AND 1),
    ADD COLUMN summary           text,
    ADD COLUMN source            text NOT NULL DEFAULT 'live' CHECK (source IN ('live', 'demo'));
CREATE INDEX conversations_started ON conversations (tenant_id, started_at DESC);
CREATE INDEX conversations_customer ON conversations (tenant_id, customer_id);

ALTER TABLE tool_calls
    ADD COLUMN offset_ms      integer,           -- from call start, for the console's timeline
    ADD COLUMN result_summary text;              -- a few words, redacted
CREATE INDEX tool_calls_conversation ON tool_calls (tenant_id, conversation_id);

CREATE TABLE call_turns (
    tenant_id   text NOT NULL,
    conversation_id uuid NOT NULL,
    seq         integer NOT NULL,
    role        text NOT NULL CHECK (role IN ('caller', 'agent')),
    text        text NOT NULL,                   -- redacted before insert
    offset_ms   integer NOT NULL,
    latency_ms  integer,                         -- agent turns only
    PRIMARY KEY (tenant_id, conversation_id, seq),
    FOREIGN KEY (tenant_id, conversation_id) REFERENCES conversations ON DELETE CASCADE
);

-- Dialled number -> tenant: the only source of tenant identity for inbound calls (CONSTRAINTS #1).
CREATE TABLE tenant_numbers (
    e164        text PRIMARY KEY,
    tenant_id   text NOT NULL REFERENCES tenants
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['travel_customers', 'call_turns', 'tenant_numbers'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO travel_app', t);
    END LOOP;
END $$;

-- The webhook must find the tenant before it knows the tenant, so this one read crosses tenants. resolve_tenant()
-- runs as the table owner (SECURITY DEFINER) and returns a single id for an exact number, nothing else: the
-- narrowest bypass that works. The policy lets the owner read; application queries run as travel_app and still
-- see only their own tenant's numbers.
CREATE POLICY resolve_tenant_lookup ON tenant_numbers FOR SELECT USING (current_user <> 'travel_app');
CREATE FUNCTION resolve_tenant(dialled text) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public
    AS $$ SELECT tenant_id FROM tenant_numbers WHERE e164 = dialled $$;
REVOKE ALL ON FUNCTION resolve_tenant(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_tenant(text) TO travel_app;

-- The console shows which migrations ran; it reads as travel_app like every other application query.
GRANT SELECT ON schema_migrations TO travel_app;
