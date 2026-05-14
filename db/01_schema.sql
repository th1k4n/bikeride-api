CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email CITEXT NOT NULL,
    phone_e164 TEXT,
    full_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'suspended')),
    stored_money_cents BIGINT NOT NULL DEFAULT 0 CHECK (stored_money_cents >= 0),
    currency CHAR(3) NOT NULL DEFAULT 'HKD',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_users_email_active
    ON users (email)
    WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX uq_users_phone_active
    ON users (phone_e164)
    WHERE phone_e164 IS NOT NULL AND deleted_at IS NULL;

CREATE TABLE locations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,
    location_type TEXT NOT NULL CHECK (location_type IN ('zone', 'parking_hint', 'service_area')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ
);

CREATE INDEX idx_locations_lat_lng ON locations (latitude, longitude);

CREATE TABLE lock_devices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    hardware_serial TEXT NOT NULL,
    firmware_version TEXT,
    comms_protocol TEXT NOT NULL DEFAULT 'mqtt',
    status TEXT NOT NULL CHECK (status IN ('online', 'offline', 'degraded')),
    last_heartbeat_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_lock_devices_serial_active
    ON lock_devices (hardware_serial)
    WHERE deleted_at IS NULL;

CREATE INDEX idx_lock_devices_status ON lock_devices (status);
CREATE INDEX idx_lock_devices_heartbeat ON lock_devices (last_heartbeat_at);

CREATE TABLE bikes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    bike_code TEXT NOT NULL,
    model TEXT,
    status TEXT NOT NULL CHECK (status IN ('available', 'reserved', 'in_use', 'maintenance', 'offline')),
    lock_device_id UUID REFERENCES lock_devices (id),
    last_known_location_id UUID REFERENCES locations (id),
    battery_pct SMALLINT CHECK (battery_pct BETWEEN 0 AND 100),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_bikes_code_active
    ON bikes (bike_code)
    WHERE deleted_at IS NULL;

CREATE INDEX idx_bikes_status ON bikes (status);
CREATE INDEX idx_bikes_location ON bikes (last_known_location_id);

CREATE TABLE pricing_plans (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    unlock_fee_cents INTEGER NOT NULL DEFAULT 0,
    per_minute_cents INTEGER NOT NULL DEFAULT 0,
    paused_per_minute_cents INTEGER NOT NULL DEFAULT 0,
    grace_period_minutes INTEGER NOT NULL DEFAULT 0 CHECK (grace_period_minutes >= 0),
    billing_interval_minutes INTEGER NOT NULL DEFAULT 1 CHECK (billing_interval_minutes > 0),
    daily_cap_cents INTEGER CHECK (daily_cap_cents IS NULL OR daily_cap_cents >= 0),
    currency CHAR(3) NOT NULL,
    effective_from TIMESTAMPTZ NOT NULL,
    effective_to TIMESTAMPTZ,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ
);

CREATE INDEX idx_pricing_plans_active ON pricing_plans (is_active);
CREATE INDEX idx_pricing_plans_window ON pricing_plans (effective_from, effective_to);

CREATE TABLE rides (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users (id),
    bike_id UUID NOT NULL REFERENCES bikes (id),
    status TEXT NOT NULL CHECK (status IN ('starting', 'active', 'ending', 'completed', 'cancelled', 'failed')),
    started_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    start_latitude DOUBLE PRECISION,
    start_longitude DOUBLE PRECISION,
    end_latitude DOUBLE PRECISION,
    end_longitude DOUBLE PRECISION,
    pricing_plan_id UUID NOT NULL REFERENCES pricing_plans (id),
    subtotal_cents INTEGER NOT NULL DEFAULT 0,
    total_cents INTEGER NOT NULL DEFAULT 0,
    currency CHAR(3) NOT NULL DEFAULT 'HKD',
    ended_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ
);

ALTER TABLE rides
    ADD CONSTRAINT chk_rides_start_coordinates_range CHECK (
        (start_latitude IS NULL OR start_latitude BETWEEN -90 AND 90)
        AND (start_longitude IS NULL OR start_longitude BETWEEN -180 AND 180)
    );

ALTER TABLE rides
    ADD CONSTRAINT chk_rides_end_coordinates_range CHECK (
        (end_latitude IS NULL OR end_latitude BETWEEN -90 AND 90)
        AND (end_longitude IS NULL OR end_longitude BETWEEN -180 AND 180)
    );

ALTER TABLE rides
    ADD CONSTRAINT chk_rides_start_coordinates_pair CHECK (
        (start_latitude IS NULL) = (start_longitude IS NULL)
    );

ALTER TABLE rides
    ADD CONSTRAINT chk_rides_end_coordinates_pair CHECK (
        (end_latitude IS NULL) = (end_longitude IS NULL)
    );

CREATE INDEX idx_rides_user ON rides (user_id);
CREATE INDEX idx_rides_bike ON rides (bike_id);
CREATE INDEX idx_rides_status ON rides (status);
CREATE INDEX idx_rides_started_at ON rides (started_at);

CREATE INDEX idx_rides_active
    ON rides (status)
    WHERE status IN ('starting', 'active', 'ending') AND deleted_at IS NULL;

CREATE UNIQUE INDEX uq_rides_one_active_per_user
    ON rides (user_id)
    WHERE status IN ('starting', 'active', 'ending') AND deleted_at IS NULL;

CREATE UNIQUE INDEX uq_rides_one_active_per_bike
    ON rides (bike_id)
    WHERE status IN ('starting', 'active', 'ending') AND deleted_at IS NULL;

CREATE TABLE lock_commands (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ride_id UUID REFERENCES rides (id),
    bike_id UUID NOT NULL REFERENCES bikes (id),
    lock_device_id UUID NOT NULL REFERENCES lock_devices (id),
    command_type TEXT NOT NULL CHECK (command_type IN ('unlock', 'lock', 'ping', 'immobilize')),
    idempotency_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'sent', 'acknowledged', 'failed', 'timed_out')),
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    acknowledged_at TIMESTAMPTZ,
    error_message TEXT,
    deleted_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_lock_commands_idempotency_active
    ON lock_commands (idempotency_key)
    WHERE deleted_at IS NULL;

CREATE INDEX idx_lock_commands_device_requested ON lock_commands (lock_device_id, requested_at);
CREATE INDEX idx_lock_commands_status ON lock_commands (status);

CREATE TABLE ride_events (
    id BIGSERIAL PRIMARY KEY,
    ride_id UUID NOT NULL REFERENCES rides (id),
    event_type TEXT NOT NULL,
    event_time TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload_json JSONB NOT NULL,
    deleted_at TIMESTAMPTZ
);

CREATE INDEX idx_ride_events_ride_time ON ride_events (ride_id, event_time);
CREATE INDEX idx_ride_events_type ON ride_events (event_type);
CREATE INDEX idx_ride_events_payload_gin ON ride_events USING GIN (payload_json);

CREATE TABLE idempotency_keys (
    id BIGSERIAL PRIMARY KEY,
    idempotency_key TEXT NOT NULL,
    operation TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_idempotency_operation_key_active
    ON idempotency_keys (operation, idempotency_key)
    WHERE deleted_at IS NULL;
