-- Console RBAC, tenant call excerpts and traveller delivery
-- (spec docs/superpowers/specs/2026-12-26-rbac-traveller-delivery-design.md).
--
-- 1. Console identity lives in its own role, console_auth. travel_app (the voice gateway and every tenant query) gets
--    no grant on these tables, so tenant code can never read a password hash or a session.
-- 2. partner_settings: the platform admin's per-supplier switch for call excerpts (platform-owned rows, RLS).
-- 3. traveller_contacts / traveller_messages: a customer's confirmed email and Telegram, and the outbox the courier
--    sends from. Both platform-owned (the platform owns customers), RLS like every tenant table (CONSTRAINTS #2).

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'console_auth') THEN
        CREATE ROLE console_auth NOLOGIN;
    END IF;
    EXECUTE format('GRANT console_auth TO %I', current_user);
END $$;

-- --- 1. console identity ---

CREATE TABLE console_users (
    user_id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         text NOT NULL CHECK (email = lower(email) AND email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
    name          text NOT NULL DEFAULT '',
    password_hash text NOT NULL,
    role          text NOT NULL CHECK (role IN ('platform_admin', 'tenant_user')),
    tenant_id     text NOT NULL REFERENCES tenants,
    active        boolean NOT NULL DEFAULT true,
    failed_logins integer NOT NULL DEFAULT 0,
    locked_until  timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX console_users_email ON console_users (email);

-- A platform admin belongs to the platform account; a tenant user to a supplier. Checked in the database so no CLI
-- slip or future endpoint can create a tenant user pinned to the platform (which would open every platform page).
CREATE FUNCTION console_user_tenant_check() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public
    AS $$
DECLARE k text;
BEGIN
    SELECT kind INTO k FROM tenants WHERE tenant_id = NEW.tenant_id;
    IF (NEW.role = 'platform_admin' AND k IS DISTINCT FROM 'platform')
       OR (NEW.role = 'tenant_user' AND k IS DISTINCT FROM 'supplier') THEN
        RAISE EXCEPTION 'role % cannot belong to tenant % (kind %)', NEW.role, NEW.tenant_id, k;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER console_users_tenant BEFORE INSERT OR UPDATE OF role, tenant_id ON console_users
    FOR EACH ROW EXECUTE FUNCTION console_user_tenant_check();

-- Only the SHA-256 of the cookie token is stored: a leaked table row cannot be replayed as a cookie.
CREATE TABLE console_sessions (
    token_hash bytea PRIMARY KEY,
    user_id    uuid NOT NULL REFERENCES console_users ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_seen  timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz
);
CREATE INDEX console_sessions_user ON console_sessions (user_id);

CREATE TABLE console_audit (
    seq     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at      timestamptz NOT NULL DEFAULT now(),
    user_id uuid,                 -- NULL for a failed login with an unknown email
    action  text NOT NULL,        -- login_ok, login_failed, login_locked, logout, sharing_changed
    detail  jsonb NOT NULL DEFAULT '{}'
);

-- console_users carries a tenant_id (the membership), so it keeps the house rule that every table with one is under
-- forced RLS: only console_auth has a policy, so any other non-superuser role sees no rows even if granted.
ALTER TABLE console_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE console_users FORCE ROW LEVEL SECURITY;
CREATE POLICY console_auth_only ON console_users TO console_auth USING (true) WITH CHECK (true);

REVOKE ALL ON console_users, console_sessions, console_audit FROM PUBLIC;
REVOKE ALL ON console_users, console_sessions, console_audit FROM travel_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON console_users, console_sessions, console_audit TO console_auth;

-- Who on the platform read a supplier's rows (console user id). NULL for rows written before this migration.
ALTER TABLE platform_reads ADD COLUMN actor uuid;

-- --- 2. tenant call excerpts ---

CREATE TABLE partner_settings (
    tenant_id          text NOT NULL REFERENCES tenants,   -- the platform account
    supplier_tenant_id text NOT NULL REFERENCES tenants,
    share_excerpts     boolean NOT NULL DEFAULT false,
    updated_at         timestamptz NOT NULL DEFAULT now(),
    updated_by         uuid,
    PRIMARY KEY (tenant_id, supplier_tenant_id)
);

-- [{role, text}] redacted turns around this supplier's part of the call; written only while the switch is on.
ALTER TABLE partner_calls ADD COLUMN excerpt jsonb;

-- --- 3. traveller contacts and outbox ---

CREATE TABLE traveller_contacts (
    tenant_id       text NOT NULL REFERENCES tenants,
    contact_id      uuid NOT NULL DEFAULT gen_random_uuid(),
    customer_id     uuid NOT NULL,
    channel         text NOT NULL CHECK (channel IN ('email', 'telegram')),
    address         text NOT NULL CHECK (address !~ '[\r\n]'),  -- lower-case email, or E.164 phone for Telegram
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'verified', 'revoked')),
    code_hash       bytea,                -- email: SHA-256 of the 6-character code
    code_expires_at timestamptz,
    code_attempts   integer NOT NULL DEFAULT 0,
    link_hash       bytea,                -- telegram: SHA-256 of the one-time deep-link token
    link_expires_at timestamptz,
    telegram_chat_id bigint,
    verified_at     timestamptz,
    added_conversation_id uuid,
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, contact_id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES travel_customers
);
CREATE UNIQUE INDEX traveller_contacts_address ON traveller_contacts (tenant_id, customer_id, channel, address);
CREATE UNIQUE INDEX traveller_contacts_link ON traveller_contacts (link_hash) WHERE link_hash IS NOT NULL;

CREATE TABLE traveller_messages (
    tenant_id       text NOT NULL REFERENCES tenants,
    message_id      uuid NOT NULL DEFAULT gen_random_uuid(),
    contact_id      uuid NOT NULL,
    customer_id     uuid NOT NULL,
    kind            text NOT NULL CHECK (kind IN ('verify_code', 'telegram_link', 'trip_summary', 'call_transcript',
                                                  'contact_added')),
    dedupe_key      text NOT NULL,
    subject         text NOT NULL,
    body            text NOT NULL,
    status          text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'sent', 'failed', 'suppressed')),
    attempts        integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_error      text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    sent_at         timestamptz,
    PRIMARY KEY (tenant_id, message_id),
    FOREIGN KEY (tenant_id, contact_id) REFERENCES traveller_contacts
);
CREATE UNIQUE INDEX traveller_messages_dedupe ON traveller_messages (tenant_id, dedupe_key);
CREATE INDEX traveller_messages_due ON traveller_messages (tenant_id, next_attempt_at) WHERE status = 'queued';

-- Saving a contact uses the same read-back-and-yes guard as book / change / cancel.
ALTER TABLE pending_confirmations
    DROP CONSTRAINT pending_confirmations_action_check,
    ADD CONSTRAINT pending_confirmations_action_check CHECK (action IN ('book', 'change', 'cancel', 'contact'));

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['partner_settings', 'traveller_contacts', 'traveller_messages'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO travel_app', t);
    END LOOP;
END $$;
