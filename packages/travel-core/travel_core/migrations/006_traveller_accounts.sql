-- Traveller accounts for the web portal, and the booking confirmation email (DECISIONS H-039, H-040).
--
-- 1. traveller_accounts: who signs in on the web page, and which customer record is theirs. Tenant code (travel_app)
--    may read it (the console shows it, the gateway checks it) but never write it.
-- 2. traveller_login_codes / traveller_sessions: hashes only, and only for the traveller_auth role. travel_app has no
--    grant, so nothing the agent can reach is able to read or forge a session (same split as console_auth, 005).
-- 3. traveller_messages: a new kind, and which trip a message is about (the console shows "emailed" per booking).

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'traveller_auth') THEN
        CREATE ROLE traveller_auth NOLOGIN;
    END IF;
    EXECUTE format('GRANT traveller_auth TO %I', current_user);
END $$;

-- No foreign key to travel_customers: the demo reset deletes customers but must not sign travellers out. The name is
-- kept here so the customer record can be made again (travellers.py _provide_customer).
CREATE TABLE traveller_accounts (
    tenant_id     text NOT NULL REFERENCES tenants,
    account_id    uuid NOT NULL DEFAULT gen_random_uuid(),
    email         text NOT NULL CHECK (email = lower(email) AND email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
    first_name    text,
    last_name     text,
    customer_id   uuid,
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, account_id)
);
CREATE UNIQUE INDEX traveller_accounts_email ON traveller_accounts (tenant_id, email);
CREATE UNIQUE INDEX traveller_accounts_customer ON traveller_accounts (tenant_id, customer_id)
    WHERE customer_id IS NOT NULL;

-- One row per emailed code. The browser holds challenge_id, so someone else asking for a code for the same address
-- neither replaces this one nor uses up its tries.
CREATE TABLE traveller_login_codes (
    tenant_id    text NOT NULL REFERENCES tenants,
    challenge_id uuid NOT NULL DEFAULT gen_random_uuid(),
    email        text NOT NULL,
    code_hash    bytea,
    attempts     integer NOT NULL DEFAULT 0,
    expires_at   timestamptz NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, challenge_id)
);
CREATE INDEX traveller_login_codes_email ON traveller_login_codes (tenant_id, email, created_at);

CREATE TABLE traveller_sessions (
    tenant_id  text NOT NULL,
    token_hash bytea NOT NULL,
    account_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    PRIMARY KEY (tenant_id, token_hash),
    FOREIGN KEY (tenant_id, account_id) REFERENCES traveller_accounts ON DELETE CASCADE
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['traveller_accounts', 'traveller_login_codes', 'traveller_sessions'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I TO traveller_auth
                        USING (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('REVOKE ALL ON %I FROM PUBLIC', t);
        EXECUTE format('REVOKE ALL ON %I FROM travel_app', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO traveller_auth', t);
    END LOOP;
END $$;
CREATE POLICY tenant_read ON traveller_accounts FOR SELECT TO travel_app
    USING (tenant_id = current_setting('app.tenant_id', true));
GRANT SELECT ON traveller_accounts TO travel_app;

ALTER TABLE traveller_messages
    ADD COLUMN reference text,
    DROP CONSTRAINT traveller_messages_kind_check,
    ADD CONSTRAINT traveller_messages_kind_check CHECK (kind IN ('verify_code', 'telegram_link', 'trip_summary',
                                                                 'booking_confirmation', 'call_transcript',
                                                                 'contact_added'));
CREATE INDEX traveller_messages_reference ON traveller_messages (tenant_id, reference) WHERE reference IS NOT NULL;
-- Signing in looks up which customers confirmed this address (the unique index in 005 starts with the customer).
CREATE INDEX traveller_contacts_by_address ON traveller_contacts (tenant_id, address);
-- The bookings page finds the conversation that booked each trip.
CREATE INDEX conversations_booking_reference ON conversations (tenant_id, booking_reference)
    WHERE booking_reference IS NOT NULL;
