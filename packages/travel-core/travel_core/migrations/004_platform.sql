-- Dora, the platform agent (spec docs/superpowers/specs/2026-12-26-dora-platform-console-design.md).
--
-- We are the platform: one account (kind 'platform') owns the phone number, Dora, the calls, the customers and the
-- trips. Tenants (kind 'supplier') supply flights, hotels and cars and have no agent. RLS policies are unchanged:
-- the two new tables are tenant-owned like every other (CONSTRAINTS #2).

ALTER TABLE tenants
    ADD COLUMN kind text NOT NULL DEFAULT 'supplier' CHECK (kind IN ('platform', 'supplier')),
    ALTER COLUMN agent_name DROP NOT NULL,
    ALTER COLUMN persona DROP NOT NULL,
    ALTER COLUMN voice DROP NOT NULL;
-- At most one platform account; the console finds it by kind.
CREATE UNIQUE INDEX tenants_one_platform ON tenants (kind) WHERE kind = 'platform';

-- Fold an existing Harborline account (the seller of record, which already behaved like an aggregator) into the
-- platform account, keeping its live calls, customers and trips. Composite foreign keys have no ON UPDATE CASCADE,
-- so the move runs with FK triggers off (session_replication_role = replica: needs the superuser migration login,
-- which also bypasses RLS) and renames parents and children in one transaction. Fresh databases skip it.
DO $$
DECLARE t text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM tenants WHERE tenant_id = 'harborline') THEN
        RETURN;
    END IF;
    SET LOCAL session_replication_role = replica;
    INSERT INTO tenants (tenant_id, name, agent_name, persona, voice, handoff_number, service_fee_per_traveller, kind)
        SELECT 'platform', 'travel.voice.ai', 'Dora', persona, 'aura-2-thalia-en', handoff_number,
               service_fee_per_traveller, 'platform'
        FROM tenants WHERE tenant_id = 'harborline';
    -- Every tenant-owned table, then every column that names a seller.
    FOR t IN SELECT table_name FROM information_schema.columns
             WHERE table_schema = 'public' AND column_name = 'tenant_id' AND table_name <> 'tenants' LOOP
        EXECUTE format('UPDATE %I SET tenant_id = ''platform'' WHERE tenant_id = ''harborline''', t);
    END LOOP;
    FOR t IN SELECT table_name FROM information_schema.columns
             WHERE table_schema = 'public' AND column_name = 'seller_tenant_id' LOOP
        EXECUTE format('UPDATE %I SET seller_tenant_id = ''platform'' WHERE seller_tenant_id = ''harborline''', t);
    END LOOP;
    DELETE FROM tenants WHERE tenant_id = 'harborline';
    SET LOCAL session_replication_role = origin;
    -- Suppliers have no agent any more ("at least at the current moment", owner decision 3).
    UPDATE tenants SET agent_name = NULL, persona = NULL, voice = NULL WHERE kind = 'supplier';
    DELETE FROM tenant_numbers WHERE tenant_id <> 'platform';
END $$;

-- Stale data from before the platform model (owner request 2026-12-26): calls answered by a supplier's own agent
-- (Skyline owned the number until 2026-12-25). No call reaches a supplier any more, so their call records go.
DELETE FROM call_turns WHERE tenant_id IN (SELECT tenant_id FROM tenants WHERE kind = 'supplier');
DELETE FROM tool_calls WHERE tenant_id IN (SELECT tenant_id FROM tenants WHERE kind = 'supplier');
DELETE FROM pending_confirmations WHERE tenant_id IN (SELECT tenant_id FROM tenants WHERE kind = 'supplier');
DELETE FROM conversations WHERE tenant_id IN (SELECT tenant_id FROM tenants WHERE kind = 'supplier');

-- Supplier side: what Dora did with this supplier on one platform call, written in the supplier's own tenant when
-- the call ends (fire-and-forget, CONSTRAINTS #5). The supplier's console reads only these rows: never the
-- platform's transcript, the caller's phone or email (BUSINESS trip rule 9).
CREATE TABLE partner_calls (
    tenant_id        text NOT NULL REFERENCES tenants,
    conversation_id  uuid NOT NULL,
    seller_tenant_id text NOT NULL,
    started_at       timestamptz NOT NULL,
    ended_at         timestamptz,
    outcome          text,
    intent           text,
    actions          text[] NOT NULL DEFAULT '{}',   -- distinct hop actions that succeeded: search, quote, book, ...
    confirmations    text[] NOT NULL DEFAULT '{}',   -- this supplier's confirmations touched on the call
    travellers       text[] NOT NULL DEFAULT '{}',
    billable         boolean NOT NULL DEFAULT false, -- a book / change / cancel succeeded here (BUSINESS money rules)
    minute_charge    integer NOT NULL DEFAULT 0,     -- this supplier's share of the per-minute charge, paise
                                                     -- (travel_core.billing.minute_shares)
    source           text NOT NULL DEFAULT 'live' CHECK (source IN ('live', 'demo')),
    PRIMARY KEY (tenant_id, conversation_id)
);
CREATE INDEX partner_calls_started ON partner_calls (tenant_id, started_at DESC);

-- One row per platform-console request that read this tenant's rows: the audit the platform super-admin path owes
-- (CONSTRAINTS #2). Written by the console, in the tenant it read.
CREATE TABLE platform_reads (
    tenant_id text NOT NULL REFERENCES tenants,
    seq       bigint GENERATED ALWAYS AS IDENTITY,
    at        timestamptz NOT NULL DEFAULT now(),
    endpoint  text NOT NULL,
    PRIMARY KEY (tenant_id, seq)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['partner_calls', 'platform_reads'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO travel_app', t);
    END LOOP;
END $$;

-- The console finds the platform account before it knows its id, so this one read crosses tenants, the same way as
-- resolve_tenant() (002): a SECURITY DEFINER function that returns one id and nothing else. The policy lets the
-- owner read tenants; application queries run as travel_app and still see only their own tenant's row.
CREATE POLICY platform_lookup ON tenants FOR SELECT USING (current_user <> 'travel_app');
CREATE FUNCTION platform_tenant() RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public
    AS $$ SELECT tenant_id FROM tenants WHERE kind = 'platform' $$;
REVOKE ALL ON FUNCTION platform_tenant() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform_tenant() TO travel_app;
