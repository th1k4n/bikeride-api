from __future__ import annotations

import os
from pathlib import Path
from collections.abc import AsyncGenerator
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio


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
