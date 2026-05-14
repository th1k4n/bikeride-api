from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any, cast
from uuid import UUID
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from main import create_user, end_ride, get_ride, get_ride_cost, start_ride
from schemas import RideEndIn, RideStartIn, UserCreate


ROOT_DIR = Path(__file__).resolve().parents[1]
SCHEMA_SQL = ROOT_DIR / "db" / "01_schema.sql"
SEED_SQL = ROOT_DIR / "db" / "02_seed.sql"


def _database_url() -> str:
    return os.getenv(
        "TEST_DATABASE_URL", "postgresql://bikerent:bikerent@localhost:5432/bikerent"
    )


@pytest_asyncio.fixture
async def db_conn() -> AsyncGenerator[asyncpg.Connection, None]:
    try:
        conn = await asyncpg.connect(dsn=_database_url())
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"database unavailable for integration tests: {exc}")

    exists = await conn.fetchval("SELECT to_regclass('public.users') IS NOT NULL")
    if not exists:
        await conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
        await conn.execute(SEED_SQL.read_text(encoding="utf-8"))

    await conn.execute("ALTER TABLE users ALTER COLUMN currency SET DEFAULT 'HKD'")
    await conn.execute("ALTER TABLE rides ALTER COLUMN currency SET DEFAULT 'HKD'")
    await conn.execute(
        """
        ALTER TABLE pricing_plans
        ADD COLUMN IF NOT EXISTS grace_period_minutes INTEGER NOT NULL DEFAULT 0
            CHECK (grace_period_minutes >= 0)
        """
    )
    await conn.execute(
        """
        ALTER TABLE pricing_plans
        ADD COLUMN IF NOT EXISTS billing_interval_minutes INTEGER NOT NULL DEFAULT 1
            CHECK (billing_interval_minutes > 0)
        """
    )
    await conn.execute(
        """
        ALTER TABLE pricing_plans
        ADD COLUMN IF NOT EXISTS daily_cap_cents INTEGER
            CHECK (daily_cap_cents IS NULL OR daily_cap_cents >= 0)
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS idempotency_keys (
            id BIGSERIAL PRIMARY KEY,
            idempotency_key TEXT NOT NULL,
            operation TEXT NOT NULL,
            request_hash TEXT NOT NULL,
            status_code INTEGER NOT NULL,
            response_json JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            deleted_at TIMESTAMPTZ
        )
        """
    )
    await conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_idempotency_operation_key_active
        ON idempotency_keys (operation, idempotency_key)
        WHERE deleted_at IS NULL
        """
    )

    yield conn
    await conn.close()


@pytest_asyncio.fixture
async def db_tx(
    db_conn: asyncpg.Connection,
) -> AsyncGenerator[asyncpg.Connection, None]:
    tx = db_conn.transaction()
    await tx.start()
    try:
        yield db_conn
    finally:
        await tx.rollback()


@pytest.mark.asyncio
async def test_soft_delete_filters_active_user(db_tx: asyncpg.Connection) -> None:
    email = f"soft-{uuid4()}@example.com"
    user_id = await db_tx.fetchval(
        """
        INSERT INTO users (email, full_name, status, stored_money_cents, currency)
        VALUES ($1, 'Soft Delete User', 'active', 500, 'HKD')
        RETURNING id
        """,
        email,
    )

    await db_tx.execute(
        "UPDATE users SET deleted_at = now(), status = 'suspended' WHERE id = $1",
        user_id,
    )
    active_count = await db_tx.fetchval(
        "SELECT count(*) FROM users WHERE id = $1 AND deleted_at IS NULL", user_id
    )
    assert active_count == 0


@pytest.mark.asyncio
async def test_email_unique_index_respects_soft_delete(
    db_tx: asyncpg.Connection,
) -> None:
    email = f"reuse-{uuid4()}@example.com"
    first_id = await db_tx.fetchval(
        """
        INSERT INTO users (email, full_name, status, stored_money_cents, currency)
        VALUES ($1, 'First User', 'active', 300, 'HKD')
        RETURNING id
        """,
        email,
    )
    await db_tx.execute("UPDATE users SET deleted_at = now() WHERE id = $1", first_id)

    second_id = await db_tx.fetchval(
        """
        INSERT INTO users (email, full_name, status, stored_money_cents, currency)
        VALUES ($1, 'Second User', 'active', 400, 'HKD')
        RETURNING id
        """,
        email,
    )
    assert second_id is not None


@pytest.mark.asyncio
async def test_active_ride_uniqueness_per_user(db_tx: asyncpg.Connection) -> None:
    lock_serial = f"LOCK-{uuid4()}"
    lock_id = await db_tx.fetchval(
        """
        INSERT INTO lock_devices (hardware_serial, comms_protocol, status)
        VALUES ($1, 'mqtt', 'online')
        RETURNING id
        """,
        lock_serial,
    )
    bike_code_a = f"BIKE-A-{uuid4()}"
    bike_code_b = f"BIKE-B-{uuid4()}"
    bike_a_id = await db_tx.fetchval(
        """
        INSERT INTO bikes (bike_code, status, lock_device_id)
        VALUES ($1, 'available', $2)
        RETURNING id
        """,
        bike_code_a,
        lock_id,
    )
    bike_b_id = await db_tx.fetchval(
        """
        INSERT INTO bikes (bike_code, status, lock_device_id)
        VALUES ($1, 'available', $2)
        RETURNING id
        """,
        bike_code_b,
        lock_id,
    )

    user_email = f"ride-{uuid4()}@example.com"
    user_id = await db_tx.fetchval(
        """
        INSERT INTO users (email, full_name, status, stored_money_cents, currency)
        VALUES ($1, 'Ride User', 'active', 1000, 'HKD')
        RETURNING id
        """,
        user_email,
    )

    plan_id = await db_tx.fetchval(
        """
        INSERT INTO pricing_plans (
            name, unlock_fee_cents, per_minute_cents, paused_per_minute_cents,
            currency, effective_from, is_active
        )
        VALUES ($1, 100, 20, 10, 'HKD', now(), TRUE)
        RETURNING id
        """,
        f"Plan-{uuid4()}",
    )

    await db_tx.execute(
        """
        INSERT INTO rides (user_id, bike_id, status, pricing_plan_id, currency)
        VALUES ($1, $2, 'active', $3, 'HKD')
        """,
        user_id,
        bike_a_id,
        plan_id,
    )

    with pytest.raises(asyncpg.UniqueViolationError):
        await db_tx.execute(
            """
            INSERT INTO rides (user_id, bike_id, status, pricing_plan_id, currency)
            VALUES ($1, $2, 'active', $3, 'HKD')
            """,
            user_id,
            bike_b_id,
            plan_id,
        )


@pytest.mark.asyncio
async def test_default_currency_is_hkd_for_users_and_rides(
    db_tx: asyncpg.Connection,
) -> None:
    user_id = await db_tx.fetchval(
        """
        INSERT INTO users (email, full_name, status)
        VALUES ($1, 'Default Currency User', 'active')
        RETURNING id
        """,
        f"default-currency-{uuid4()}@example.com",
    )
    user_currency = await db_tx.fetchval(
        "SELECT currency FROM users WHERE id = $1", user_id
    )
    assert user_currency == "HKD"

    lock_id = await db_tx.fetchval(
        """
        INSERT INTO lock_devices (hardware_serial, comms_protocol, status)
        VALUES ($1, 'mqtt', 'online')
        RETURNING id
        """,
        f"LOCK-DEFAULT-{uuid4()}",
    )
    bike_id = await db_tx.fetchval(
        """
        INSERT INTO bikes (bike_code, status, lock_device_id)
        VALUES ($1, 'available', $2)
        RETURNING id
        """,
        f"BIKE-DEFAULT-{uuid4()}",
        lock_id,
    )
    plan_id = await db_tx.fetchval(
        """
        INSERT INTO pricing_plans (
            name, unlock_fee_cents, per_minute_cents, paused_per_minute_cents,
            currency, effective_from, is_active
        )
        VALUES ($1, 100, 20, 10, 'HKD', now(), TRUE)
        RETURNING id
        """,
        f"Default-Plan-{uuid4()}",
    )
    ride_id = await db_tx.fetchval(
        """
        INSERT INTO rides (user_id, bike_id, status, pricing_plan_id)
        VALUES ($1, $2, 'active', $3)
        RETURNING id
        """,
        user_id,
        bike_id,
        plan_id,
    )
    ride_currency = await db_tx.fetchval(
        "SELECT currency FROM rides WHERE id = $1", ride_id
    )
    assert ride_currency == "HKD"


class _AcquireConn:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def __aenter__(self) -> asyncpg.Connection:
        return self._conn

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


class _PoolFromConn:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    def acquire(self) -> _AcquireConn:
        return _AcquireConn(self._conn)


class _RequestPath:
    def __init__(self, path: str) -> None:
        self.path = path


class _RequestStub:
    def __init__(self, path: str) -> None:
        self.url = _RequestPath(path)


async def _create_active_ride(
    db_tx: asyncpg.Connection,
    *,
    user_balance_cents: int,
    started_at_sql_interval: str,
) -> tuple[UUID, UUID]:
    lock_id = cast(
        UUID,
        await db_tx.fetchval(
            """
        INSERT INTO lock_devices (hardware_serial, comms_protocol, status)
        VALUES ($1, 'mqtt', 'online')
        RETURNING id
        """,
            f"LOCK-BILL-{uuid4()}",
        ),
    )
    bike_id = cast(
        UUID,
        await db_tx.fetchval(
            """
        INSERT INTO bikes (bike_code, status, lock_device_id)
        VALUES ($1, 'in_use', $2)
        RETURNING id
        """,
            f"BIKE-BILL-{uuid4()}",
            lock_id,
        ),
    )
    user_id = cast(
        UUID,
        await db_tx.fetchval(
            """
        INSERT INTO users (email, full_name, status, stored_money_cents, currency)
        VALUES ($1, 'Billing User', 'active', $2, 'HKD')
        RETURNING id
        """,
            f"billing-{uuid4()}@example.com",
            user_balance_cents,
        ),
    )
    plan_id = cast(
        UUID,
        await db_tx.fetchval(
            """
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
        VALUES ($1, 500, 20, 10, 15, 5, 2500, 'HKD', now(), TRUE)
        RETURNING id
        """,
            f"Billing-Plan-{uuid4()}",
        ),
    )
    ride_id = cast(
        UUID,
        await db_tx.fetchval(
            f"""
        INSERT INTO rides (
            user_id,
            bike_id,
            status,
            pricing_plan_id,
            started_at,
            currency
        )
        VALUES ($1, $2, 'active', $3, now() - interval '{started_at_sql_interval}', 'HKD')
        RETURNING id
        """,
            user_id,
            bike_id,
            plan_id,
        ),
    )
    return ride_id, user_id


@pytest.mark.asyncio
async def test_end_ride_api_persists_grace_period_billing(
    db_tx: asyncpg.Connection,
) -> None:
    ride_id, user_id = await _create_active_ride(
        db_tx,
        user_balance_cents=2000,
        started_at_sql_interval="10 minutes",
    )

    result = await end_ride(
        ride_id,
        RideEndIn(),
        cast(Any, _RequestStub(f"/rides/{ride_id}/end")),
        None,
        cast(Any, _PoolFromConn(db_tx)),
    )

    assert result.ride.total_cents == 500
    assert result.charged_cents == 500
    assert result.uncollected_cents == 0
    assert result.remaining_user_balance_cents == 1500

    row = await db_tx.fetchrow(
        "SELECT status, total_cents, ended_at FROM rides WHERE id = $1", ride_id
    )
    assert row is not None
    assert row["status"] == "completed"
    assert row["total_cents"] == 500
    assert row["ended_at"] is not None

    balance = await db_tx.fetchval(
        "SELECT stored_money_cents FROM users WHERE id = $1", user_id
    )
    assert balance == 1500


@pytest.mark.asyncio
async def test_end_ride_api_records_uncollected_when_balance_is_low(
    db_tx: asyncpg.Connection,
) -> None:
    ride_id, user_id = await _create_active_ride(
        db_tx,
        user_balance_cents=550,
        started_at_sql_interval="19 minutes",
    )

    result = await end_ride(
        ride_id,
        RideEndIn(),
        cast(Any, _RequestStub(f"/rides/{ride_id}/end")),
        None,
        cast(Any, _PoolFromConn(db_tx)),
    )

    assert result.ride.total_cents == 600
    assert result.charged_cents == 550
    assert result.uncollected_cents == 50
    assert result.remaining_user_balance_cents == 0

    balance = await db_tx.fetchval(
        "SELECT stored_money_cents FROM users WHERE id = $1", user_id
    )
    assert balance == 0

    event_row = await db_tx.fetchrow(
        """
        SELECT
            (payload_json->>'charged_cents')::int AS charged_cents,
            (payload_json->>'uncollected_cents')::int AS uncollected_cents
        FROM ride_events
        WHERE ride_id = $1 AND event_type = 'ride_ended'
        ORDER BY event_time DESC
        LIMIT 1
        """,
        ride_id,
    )
    assert event_row is not None
    assert event_row["charged_cents"] == 550
    assert event_row["uncollected_cents"] == 50


@pytest.mark.asyncio
async def test_end_ride_api_applies_daily_cap_in_db_totals(
    db_tx: asyncpg.Connection,
) -> None:
    ride_id, _ = await _create_active_ride(
        db_tx,
        user_balance_cents=10000,
        started_at_sql_interval="10 hours",
    )

    result = await end_ride(
        ride_id,
        RideEndIn(),
        cast(Any, _RequestStub(f"/rides/{ride_id}/end")),
        None,
        cast(Any, _PoolFromConn(db_tx)),
    )

    assert result.ride.subtotal_cents == 2500
    assert result.ride.total_cents == 2500
    assert result.charged_cents == 2500
    assert result.uncollected_cents == 0


@pytest.mark.asyncio
async def test_get_ride_returns_details(db_tx: asyncpg.Connection) -> None:
    ride_id, _ = await _create_active_ride(
        db_tx,
        user_balance_cents=5000,
        started_at_sql_interval="5 minutes",
    )

    ride = await get_ride(ride_id, cast(Any, _PoolFromConn(db_tx)))
    assert ride.id == ride_id
    assert ride.status == "active"
    assert ride.currency == "HKD"


@pytest.mark.asyncio
async def test_get_ride_cost_returns_computed_fare(db_tx: asyncpg.Connection) -> None:
    ride_id, _ = await _create_active_ride(
        db_tx,
        user_balance_cents=5000,
        started_at_sql_interval="19 minutes",
    )

    cost = await get_ride_cost(ride_id, cast(Any, _PoolFromConn(db_tx)))
    assert cost.ride_id == ride_id
    assert cost.currency == "HKD"
    assert cost.fare_cents == 600


@pytest.mark.asyncio
async def test_idempotent_create_user_returns_same_record(
    db_tx: asyncpg.Connection,
) -> None:
    payload = UserCreate(
        email=f"idem-{uuid4()}@example.com",
        full_name="Idempotent Test",
        stored_money_cents=100,
    )
    request = cast(Any, _RequestStub("/users"))
    pool = cast(Any, _PoolFromConn(db_tx))
    idem_key = f"idem-user-{uuid4()}"

    first = await create_user(payload, request, idem_key, pool)
    second = await create_user(payload, request, idem_key, pool)

    assert first.id == second.id
    count = await db_tx.fetchval(
        "SELECT count(*) FROM users WHERE email = $1", payload.email
    )
    assert count == 1


@pytest.mark.asyncio
async def test_idempotent_start_ride_returns_same_record(
    db_tx: asyncpg.Connection,
) -> None:
    user = await create_user(
        UserCreate(email=f"sr-{uuid4()}@example.com", full_name="Start Rider"),
        cast(Any, _RequestStub("/users")),
        f"user-create-{uuid4()}",
        cast(Any, _PoolFromConn(db_tx)),
    )
    lock_id = await db_tx.fetchval(
        """
        INSERT INTO lock_devices (hardware_serial, comms_protocol, status)
        VALUES ($1, 'mqtt', 'online') RETURNING id
        """,
        f"LOCK-SR-{uuid4()}",
    )
    bike_id = await db_tx.fetchval(
        """
        INSERT INTO bikes (bike_code, status, lock_device_id)
        VALUES ($1, 'available', $2) RETURNING id
        """,
        f"BIKE-SR-{uuid4()}",
        lock_id,
    )
    plan_id = await db_tx.fetchval(
        """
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
        VALUES ($1, 500, 20, 10, 15, 5, 2500, 'HKD', now(), TRUE)
        RETURNING id
        """,
        f"SR-Plan-{uuid4()}",
    )

    payload = RideStartIn(
        user_id=cast(UUID, user.id),
        bike_id=cast(UUID, bike_id),
        pricing_plan_id=cast(UUID, plan_id),
        start_latitude=22.30,
        start_longitude=114.17,
    )
    request = cast(Any, _RequestStub("/rides/start"))
    pool = cast(Any, _PoolFromConn(db_tx))
    idem_key = f"idem-ride-start-{uuid4()}"

    first = await start_ride(payload, request, idem_key, pool)
    second = await start_ride(payload, request, idem_key, pool)
    assert first.id == second.id
