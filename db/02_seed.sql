INSERT INTO locations (name, latitude, longitude, location_type, is_active)
VALUES
    ('Central Zone', 22.2819, 114.1589, 'zone', TRUE),
    ('Tsim Sha Tsui Parking Hint', 22.2988, 114.1722, 'parking_hint', TRUE),
    ('Hong Kong Service Area', 22.3193, 114.1694, 'service_area', TRUE)
ON CONFLICT DO NOTHING;

INSERT INTO lock_devices (hardware_serial, firmware_version, comms_protocol, status)
VALUES
    ('LOCK-0001', '1.0.0', 'mqtt', 'online'),
    ('LOCK-0002', '1.0.1', 'mqtt', 'online')
ON CONFLICT DO NOTHING;

WITH loc AS (
    SELECT id FROM locations WHERE deleted_at IS NULL ORDER BY created_at LIMIT 1
), locks AS (
    SELECT id FROM lock_devices WHERE deleted_at IS NULL ORDER BY created_at LIMIT 2
)
INSERT INTO bikes (bike_code, model, status, lock_device_id, last_known_location_id, battery_pct)
SELECT
    v.bike_code,
    v.model,
    'available',
    l.id,
    (SELECT id FROM loc),
    v.battery
FROM (VALUES
    ('BIKE-001', 'urban', 92),
    ('BIKE-002', 'urban', 88)
) AS v(bike_code, model, battery)
JOIN LATERAL (
    SELECT id FROM locks ORDER BY id LIMIT 1 OFFSET CASE WHEN v.bike_code = 'BIKE-001' THEN 0 ELSE 1 END
) l ON TRUE
ON CONFLICT DO NOTHING;

INSERT INTO users (email, phone_e164, full_name, status, stored_money_cents, currency)
VALUES
    ('alice@example.com', '+85261230001', 'Alice Rider', 'active', 2500, 'HKD'),
    ('bob@example.com', '+85261230002', 'Bob Commuter', 'active', 1200, 'HKD')
ON CONFLICT DO NOTHING;

INSERT INTO pricing_plans (
    name,
    unlock_fee_cents,
    per_minute_cents,
    paused_per_minute_cents,
    grace_period_minutes,
    billing_interval_minutes,
    daily_cap_cents,
    currency,
    effective_from,
    is_active
)
VALUES
    ('Hong Kong Standard Plan', 500, 20, 20, 15, 5, 2500, 'HKD', now() - interval '1 day', TRUE)
ON CONFLICT DO NOTHING;
