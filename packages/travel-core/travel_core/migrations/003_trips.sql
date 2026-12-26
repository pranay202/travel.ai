-- Multi-tenant trip packages (spec docs/superpowers/specs/2026-12-25-multi-tenant-trip-packages-design.md).
--
-- A seller (Harborline) sells a trip made of reservations held by suppliers (Skyline flights, Lumen hotels,
-- Roadway cars). Each reservation lives in its supplier's own rows; the seller keeps only the trip and pointers to
-- the supplier confirmations. The two-sided contract (travel_suppliers on the seller, partner_grants on the
-- supplier) is checked by tools/suppliers.py and by the backend inside each tenant's own transaction, so RLS policies
-- stay exactly as in 001/002 and no query ever sees two tenants' rows (CONSTRAINTS #2, amended 2026-12-25).
-- Money is INR minor units (paise), as everywhere else.

-- 0 = this seller charges no service fee (BUSINESS rule 10). Read only inside the seller's own transaction.
ALTER TABLE tenants
    ADD COLUMN service_fee_per_traveller integer NOT NULL DEFAULT 0 CHECK (service_fee_per_traveller >= 0);

-- A Skyline booking made for a seller's trip says who sold it, so Skyline's console can show "sold by ...".
-- 'void' = unwound free of charge because the rest of its package failed at commit (BUSINESS rule 8).
ALTER TABLE travel_bookings
    ADD COLUMN seller_tenant_id text,
    ADD COLUMN seller_reference text,
    DROP CONSTRAINT travel_bookings_status_check,
    ADD CONSTRAINT travel_bookings_status_check CHECK (status IN ('confirmed', 'cancelled', 'void'));

-- Seller side: whom this seller may sell, by item kind.
CREATE TABLE travel_suppliers (
    tenant_id          text NOT NULL REFERENCES tenants,
    supplier_tenant_id text NOT NULL,
    kind               text NOT NULL CHECK (kind IN ('flight', 'hotel', 'car')),
    PRIMARY KEY (tenant_id, supplier_tenant_id, kind)
);

-- Supplier side: which sellers this supplier lets act in its context, by item kind.
CREATE TABLE partner_grants (
    tenant_id        text NOT NULL REFERENCES tenants,
    seller_tenant_id text NOT NULL,
    kind             text NOT NULL CHECK (kind IN ('flight', 'hotel', 'car')),
    PRIMARY KEY (tenant_id, seller_tenant_id, kind)
);

-- One row per supplier hop, in the seller's tenant. Written fire-and-forget (CONSTRAINTS #5). No FK to
-- conversations: a demo reset may remove the conversation, the audit row stays.
CREATE TABLE supplier_calls (
    tenant_id          text NOT NULL,
    seq                bigint GENERATED ALWAYS AS IDENTITY,
    conversation_id    uuid,
    supplier_tenant_id text NOT NULL,
    action             text NOT NULL,          -- e.g. search, quote, book, change, cancel, void
    status             text NOT NULL,          -- 'ok', a TravelError code, or 'tool_failed'
    at                 timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, seq)
);
CREATE INDEX supplier_calls_conversation ON supplier_calls (tenant_id, conversation_id);

-- Hotel and car rate plans. *_units are nights (hotel) or days (car) charged. cutoff_hours = hours before check-in
-- or pickup after which the late rule applies; late_cancel_units NULL = cancelling after the cutoff is refused.
CREATE TABLE travel_rate_plans (
    tenant_id         text NOT NULL REFERENCES tenants,
    kind              text NOT NULL CHECK (kind IN ('hotel', 'car')),
    plan              text NOT NULL,
    price_pct         integer NOT NULL CHECK (price_pct BETWEEN 1 AND 100),
    changeable        boolean NOT NULL,
    change_fee        integer NOT NULL CHECK (change_fee >= 0),
    refundable        boolean NOT NULL,
    cancel_fee_units  integer NOT NULL CHECK (cancel_fee_units >= 0),
    cutoff_hours      integer NOT NULL CHECK (cutoff_hours >= 0),
    late_cancel_units integer CHECK (late_cancel_units >= 0),
    PRIMARY KEY (tenant_id, kind, plan)
);

CREATE TABLE travel_hotels (
    tenant_id    text NOT NULL REFERENCES tenants,
    hotel_id     text NOT NULL,
    name         text NOT NULL,
    city         text NOT NULL,
    tz           text NOT NULL,
    stars        integer NOT NULL CHECK (stars BETWEEN 1 AND 5),
    nightly_rate integer NOT NULL CHECK (nightly_rate >= 0),   -- Flexible rate, per room
    rooms        integer NOT NULL CHECK (rooms >= 0),          -- capacity per night
    PRIMARY KEY (tenant_id, hotel_id)
);

CREATE TABLE travel_cars (
    tenant_id  text NOT NULL REFERENCES tenants,
    car_id     text NOT NULL,
    brand      text NOT NULL,
    city       text NOT NULL,
    tz         text NOT NULL,
    category   text NOT NULL,
    daily_rate integer NOT NULL CHECK (daily_rate >= 0),       -- Flexible rate
    fleet      integer NOT NULL CHECK (fleet >= 0),            -- capacity per day
    PRIMARY KEY (tenant_id, car_id)
);

-- Reservations. idempotency_key = the key of the write that created the row: the void rule (BUSINESS trip rule 8)
-- only unwinds a reservation whose key starts with the failed confirmation's key. Retries use travel_item_writes.
CREATE TABLE travel_hotel_stays (
    tenant_id        text NOT NULL,
    confirmation     text NOT NULL,
    hotel_id         text NOT NULL,
    rate_plan        text NOT NULL,
    check_in         date NOT NULL,
    nights           integer NOT NULL CHECK (nights >= 1),
    guests           text[] NOT NULL,
    amount           integer NOT NULL CHECK (amount >= 0),      -- total paid for the stay
    status           text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'cancelled', 'void')),
    version          integer NOT NULL DEFAULT 1,
    idempotency_key  text,
    seller_tenant_id text,
    seller_reference text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, confirmation),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, hotel_id) REFERENCES travel_hotels
);
CREATE INDEX travel_hotel_stays_hotel ON travel_hotel_stays (tenant_id, hotel_id, check_in);

CREATE TABLE travel_car_rentals (
    tenant_id        text NOT NULL,
    confirmation     text NOT NULL,
    car_id           text NOT NULL,
    rate_plan        text NOT NULL,
    pickup_date      date NOT NULL,
    return_date      date NOT NULL CHECK (return_date >= pickup_date),
    driver           text NOT NULL,
    amount           integer NOT NULL CHECK (amount >= 0),
    status           text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'cancelled', 'void')),
    version          integer NOT NULL DEFAULT 1,
    idempotency_key  text,
    seller_tenant_id text,
    seller_reference text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, confirmation),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, car_id) REFERENCES travel_cars
);
CREATE INDEX travel_car_rentals_car ON travel_car_rentals (tenant_id, car_id, pickup_date);

-- One row per completed hotel/car write (book, change, cancel); a retry with the same key returns this reservation
-- instead of writing again. The equivalent of travel_writes, which is tied by FK to travel_bookings.
CREATE TABLE travel_item_writes (
    tenant_id       text NOT NULL,
    idempotency_key text NOT NULL,
    kind            text NOT NULL CHECK (kind IN ('hotel', 'car')),
    confirmation    text NOT NULL,
    result          jsonb NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, idempotency_key)
);

-- Seller side: the trip the caller bought, its travellers, and one row per supplier reservation.
CREATE TABLE travel_trips (
    tenant_id            text NOT NULL,
    reference            text NOT NULL,
    customer_id          uuid,
    status               text NOT NULL DEFAULT 'confirmed'
                         CHECK (status IN ('confirmed', 'partly_cancelled', 'cancelled')),
    version              integer NOT NULL DEFAULT 1,
    service_fee          integer NOT NULL DEFAULT 0 CHECK (service_fee >= 0),
    service_fee_refunded boolean NOT NULL DEFAULT false,
    idempotency_key      text,
    created_at           timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, reference),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES travel_customers
);

CREATE TABLE travel_trip_travellers (
    tenant_id  text NOT NULL,
    reference  text NOT NULL,
    position   integer NOT NULL,
    first_name text NOT NULL,
    last_name  text NOT NULL,
    PRIMARY KEY (tenant_id, reference, position),
    FOREIGN KEY (tenant_id, reference) REFERENCES travel_trips ON DELETE CASCADE
);

CREATE TABLE travel_trip_items (
    tenant_id             text NOT NULL,
    reference             text NOT NULL,
    position              integer NOT NULL,
    kind                  text NOT NULL CHECK (kind IN ('flight', 'hotel', 'car')),
    supplier_tenant_id    text NOT NULL,
    supplier_confirmation text NOT NULL,
    summary               jsonb NOT NULL,           -- what to read back and show in the console
    amount_paid           integer NOT NULL CHECK (amount_paid >= 0),
    status                text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'changed', 'cancelled')),
    PRIMARY KEY (tenant_id, reference, position),
    FOREIGN KEY (tenant_id, reference) REFERENCES travel_trips ON DELETE CASCADE
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'travel_suppliers', 'partner_grants', 'supplier_calls', 'travel_rate_plans', 'travel_hotels', 'travel_cars',
        'travel_hotel_stays', 'travel_car_rentals', 'travel_item_writes', 'travel_trips', 'travel_trip_travellers',
        'travel_trip_items'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true))', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO travel_app', t);
    END LOOP;
END $$;
