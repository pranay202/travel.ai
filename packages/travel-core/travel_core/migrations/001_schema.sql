-- Every tenant-owned table has tenant_id and an RLS policy. Application queries run as the
-- travel_app role (see db.tenant_tx), so the policies apply even when the login is a superuser.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'travel_app') THEN
        CREATE ROLE travel_app NOLOGIN;
    END IF;
    EXECUTE format('GRANT travel_app TO %I', current_user);
END $$;

CREATE TABLE tenants (
    tenant_id   text PRIMARY KEY,
    name        text NOT NULL,
    agent_name  text NOT NULL,
    persona     text NOT NULL,
    voice       text NOT NULL,
    handoff_number text
);

CREATE TABLE conversations (
    tenant_id   text NOT NULL REFERENCES tenants,
    conversation_id uuid NOT NULL DEFAULT gen_random_uuid(),
    direction   text NOT NULL CHECK (direction IN ('inbound', 'outbound', 'browser')),
    outcome     text CHECK (outcome IN ('info', 'changed', 'cancelled', 'transferred')),
    handoff_reason  text,
    handoff_summary text,
    started_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, conversation_id)
);

CREATE TABLE tool_calls (
    tenant_id   text NOT NULL,
    conversation_id uuid NOT NULL,
    seq         bigint GENERATED ALWAYS AS IDENTITY,
    name        text NOT NULL,
    args        jsonb NOT NULL,          -- redacted before insert
    status      text NOT NULL,           -- 'ok' or an error code
    duration_ms integer NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, seq),
    FOREIGN KEY (tenant_id, conversation_id) REFERENCES conversations
);

CREATE TABLE pending_confirmations (
    tenant_id   text NOT NULL,
    conversation_id uuid NOT NULL,
    confirmation_id text NOT NULL,
    action      text NOT NULL CHECK (action IN ('change', 'cancel')),
    payload     jsonb NOT NULL,          -- the exact quote read to the caller
    status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'committed', 'superseded')),
    result      jsonb,
    expires_at  timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, conversation_id, confirmation_id),
    FOREIGN KEY (tenant_id, conversation_id) REFERENCES conversations
);

-- Mock travel system. Money is in minor units (paise, cents).

CREATE TABLE travel_fare_rules (
    tenant_id   text NOT NULL REFERENCES tenants,
    fare_class  text NOT NULL,
    currency    text NOT NULL,
    changeable  boolean NOT NULL,
    change_fee  integer NOT NULL CHECK (change_fee >= 0),
    refundable  boolean NOT NULL,
    cancel_fee  integer NOT NULL CHECK (cancel_fee >= 0),
    free_if_disrupted boolean NOT NULL,  -- airline-caused: no fees, no fare difference, full refund
    baggage     text NOT NULL,
    PRIMARY KEY (tenant_id, fare_class)
);

CREATE TABLE travel_flights (
    tenant_id   text NOT NULL REFERENCES tenants,
    flight_id   text NOT NULL,           -- e.g. SK482-0110
    flight_number text NOT NULL,
    origin      text NOT NULL,
    origin_city text NOT NULL,
    origin_tz   text NOT NULL,
    destination text NOT NULL,
    destination_city text NOT NULL,
    destination_tz text NOT NULL,
    departs_at  timestamptz NOT NULL,
    arrives_at  timestamptz NOT NULL,
    status      text NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled', 'delayed', 'cancelled')),
    status_reason text,
    seats_left  integer NOT NULL CHECK (seats_left >= 0),
    fare        integer NOT NULL CHECK (fare >= 0),  -- per passenger
    PRIMARY KEY (tenant_id, flight_id)
);

CREATE TABLE travel_bookings (
    tenant_id   text NOT NULL,
    reference   text NOT NULL,
    flight_id   text NOT NULL,
    fare_class  text NOT NULL,
    fare_paid   integer NOT NULL,        -- per passenger
    status      text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'cancelled')),
    version     integer NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant_id, reference),
    FOREIGN KEY (tenant_id, flight_id) REFERENCES travel_flights,
    FOREIGN KEY (tenant_id, fare_class) REFERENCES travel_fare_rules
);

CREATE TABLE travel_passengers (
    tenant_id   text NOT NULL,
    reference   text NOT NULL,
    position    integer NOT NULL,
    first_name  text NOT NULL,
    last_name   text NOT NULL,
    PRIMARY KEY (tenant_id, reference, position),
    FOREIGN KEY (tenant_id, reference) REFERENCES travel_bookings ON DELETE CASCADE
);

-- One row per completed write; the key makes a retried write return the first result.
CREATE TABLE travel_writes (
    tenant_id   text NOT NULL,
    idempotency_key text NOT NULL,
    reference   text NOT NULL,
    result      jsonb NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, reference) REFERENCES travel_bookings ON DELETE CASCADE
);

CREATE TABLE travel_policies (
    tenant_id   text NOT NULL REFERENCES tenants,
    topic       text NOT NULL,
    body        text NOT NULL,
    search      tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('english', topic), 'A') || setweight(to_tsvector('english', body), 'B')
    ) STORED,
    PRIMARY KEY (tenant_id, topic)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'tenants', 'conversations', 'tool_calls', 'pending_confirmations', 'travel_fare_rules',
        'travel_flights', 'travel_bookings', 'travel_passengers', 'travel_writes', 'travel_policies'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO travel_app', t);
    END LOOP;
END $$;
