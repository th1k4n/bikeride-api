import os
from collections.abc import AsyncGenerator
from pathlib import Path
import re
import sys
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

SCHEMA_SQL = ROOT_DIR / "db" / "01_schema.sql"
SEED_SQL = ROOT_DIR / "db" / "02_seed.sql"

HK_LAT = 22.30
HK_LNG = 114.17
OUTSIDE_HK_LAT = 35.68
OUTSIDE_HK_LNG = 139.69


# Load environment variables from .env (simple parser with ${VAR} expansion)
env_path = ROOT_DIR / ".env"
if env_path.exists():
    text = env_path.read_text(encoding="utf-8")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1]

        def _expand(match: re.Match) -> str:
            var = match.group(1)
            return os.environ.get(var, "")

        val = re.sub(r"\$\{([^}]+)\}", _expand, val)

        if key not in os.environ:
            os.environ[key] = val


def _database_url() -> str:
    return os.getenv(
        "TEST_DATABASE_URL", "postgresql://bikerent:bikerent@localhost:5432/bikerent"
    )


async def _ensure_database_setup(conn: Any) -> None:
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


@pytest_asyncio.fixture
async def db_conn() -> AsyncGenerator[asyncpg.Connection, None]:
    try:
        conn = await asyncpg.connect(dsn=_database_url())
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"database unavailable for integration tests: {exc}")

    await _ensure_database_setup(conn)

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


async def _create_plan(conn: Any) -> UUID:
    return cast(
        UUID,
        await conn.fetchval(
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
            f"Plan-{uuid4()}",
        ),
    )
