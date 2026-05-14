from __future__ import annotations

import asyncio
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi import HTTPException
from conftest import (
    HK_LAT,
    HK_LNG,
    OUTSIDE_HK_LAT,
    OUTSIDE_HK_LNG,
    _PoolFromConn,
    _RequestStub,
    _create_plan,
    _database_url,
    _ensure_database_setup,
)
from main import (
    create_bike,
    create_user,
    delete_user,
    end_ride,
    get_ride,
    get_ride_cost,
    start_ride,
)
from schemas import BikeCreate, RideEndIn, RideStartIn, UserCreate


@pytest.mark.asyncio
async def test_full_normal_user_flow(db_tx: asyncpg.Connection) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))

    user = await create_user(
        UserCreate(
            email=f"flow-{uuid4()}@example.com",
            full_name="Flow User",
            stored_money_cents=5000,
        ),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    bike = await create_bike(
        BikeCreate(bike_code=f"FLOW-BIKE-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )
    plan_id = await _create_plan(db_tx)

    started = await start_ride(
        RideStartIn(
            user_id=user.id,
            bike_id=bike.id,
            pricing_plan_id=plan_id,
            start_latitude=HK_LAT,
            start_longitude=HK_LNG,
        ),
        cast(Any, _RequestStub("/rides/start")),
        None,
        pool,
    )
    assert started.status == "active"

    loaded = await get_ride(started.id, pool)
    assert loaded.id == started.id
    assert loaded.status == "active"

    cost = await get_ride_cost(started.id, pool)
    assert cost.ride_id == started.id
    assert cost.currency == "HKD"
    assert cost.fare_cents >= 500

    ended = await end_ride(
        started.id,
        RideEndIn(end_latitude=HK_LAT, end_longitude=HK_LNG, ended_reason="normal_end"),
        cast(Any, _RequestStub(f"/rides/{started.id}/end")),
        None,
        pool,
    )
    assert ended.ride.status == "completed"
    assert ended.remaining_user_balance_cents < 5000

    bike_status = await db_tx.fetchval(
        "SELECT status FROM bikes WHERE id = $1", bike.id
    )
    assert bike_status == "available"


@pytest.mark.asyncio
async def test_suspended_user_cannot_start_ride(db_tx: asyncpg.Connection) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))
    user = await create_user(
        UserCreate(email=f"susp-{uuid4()}@example.com", full_name="Suspended User"),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    bike = await create_bike(
        BikeCreate(bike_code=f"SUSP-BIKE-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )
    plan_id = await _create_plan(db_tx)

    await delete_user(
        user.id,
        cast(Any, _RequestStub(f"/users/{user.id}")),
        None,
        pool,
    )

    with pytest.raises(HTTPException) as exc:
        await start_ride(
            RideStartIn(
                user_id=user.id,
                bike_id=bike.id,
                pricing_plan_id=plan_id,
                start_latitude=HK_LAT,
                start_longitude=HK_LNG,
            ),
            cast(Any, _RequestStub("/rides/start")),
            None,
            pool,
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "active user not found"


@pytest.mark.asyncio
async def test_start_ride_allows_low_balance_but_end_records_uncollected(
    db_tx: asyncpg.Connection,
) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))
    user = await create_user(
        UserCreate(
            email=f"low-balance-{uuid4()}@example.com",
            full_name="Low Balance",
            stored_money_cents=100,
        ),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    bike = await create_bike(
        BikeCreate(bike_code=f"LOW-BIKE-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )
    plan_id = await _create_plan(db_tx)

    started = await start_ride(
        RideStartIn(
            user_id=user.id,
            bike_id=bike.id,
            pricing_plan_id=plan_id,
            start_latitude=HK_LAT,
            start_longitude=HK_LNG,
        ),
        cast(Any, _RequestStub("/rides/start")),
        None,
        pool,
    )
    assert started.status == "active"

    ended = await end_ride(
        started.id,
        RideEndIn(end_latitude=HK_LAT, end_longitude=HK_LNG),
        cast(Any, _RequestStub(f"/rides/{started.id}/end")),
        None,
        pool,
    )
    assert ended.charged_cents == 100
    assert ended.uncollected_cents >= 400
    assert ended.remaining_user_balance_cents == 0


@pytest.mark.asyncio
async def test_start_ride_outside_hong_kong_is_rejected(
    db_tx: asyncpg.Connection,
) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))
    user = await create_user(
        UserCreate(
            email=f"outside-start-{uuid4()}@example.com", full_name="Outside Start"
        ),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    bike = await create_bike(
        BikeCreate(bike_code=f"OUTSIDE-BIKE-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )
    plan_id = await _create_plan(db_tx)

    with pytest.raises(HTTPException) as exc:
        await start_ride(
            RideStartIn(
                user_id=user.id,
                bike_id=bike.id,
                pricing_plan_id=plan_id,
                start_latitude=OUTSIDE_HK_LAT,
                start_longitude=OUTSIDE_HK_LNG,
            ),
            cast(Any, _RequestStub("/rides/start")),
            None,
            pool,
        )
    assert exc.value.status_code == 422
    assert "outside Hong Kong region" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_end_ride_outside_hong_kong_suspends_user(
    db_tx: asyncpg.Connection,
) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))
    user = await create_user(
        UserCreate(
            email=f"outside-end-{uuid4()}@example.com",
            full_name="Outside End",
            stored_money_cents=5000,
        ),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    bike = await create_bike(
        BikeCreate(bike_code=f"END-BIKE-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )
    plan_id = await _create_plan(db_tx)

    started = await start_ride(
        RideStartIn(
            user_id=user.id,
            bike_id=bike.id,
            pricing_plan_id=plan_id,
            start_latitude=HK_LAT,
            start_longitude=HK_LNG,
        ),
        cast(Any, _RequestStub("/rides/start")),
        None,
        pool,
    )

    ended = await end_ride(
        started.id,
        RideEndIn(
            end_latitude=OUTSIDE_HK_LAT,
            end_longitude=OUTSIDE_HK_LNG,
            ended_reason="normal_end",
        ),
        cast(Any, _RequestStub(f"/rides/{started.id}/end")),
        None,
        pool,
    )
    assert ended.ride.ended_reason == "outside_hong_kong_region"

    user_status = await db_tx.fetchval(
        "SELECT status FROM users WHERE id = $1", user.id
    )
    assert user_status == "suspended"


@pytest.mark.asyncio
async def test_start_ride_accepts_hong_kong_boundary_coordinates(
    db_tx: asyncpg.Connection,
) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))
    user = await create_user(
        UserCreate(email=f"boundary-{uuid4()}@example.com", full_name="Boundary User"),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    bike = await create_bike(
        BikeCreate(bike_code=f"BOUNDARY-BIKE-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )
    plan_id = await _create_plan(db_tx)

    started = await start_ride(
        RideStartIn(
            user_id=user.id,
            bike_id=bike.id,
            pricing_plan_id=plan_id,
            start_latitude=22.15,
            start_longitude=113.83,
        ),
        cast(Any, _RequestStub("/rides/start")),
        None,
        pool,
    )
    assert started.status == "active"


@pytest.mark.asyncio
async def test_concurrent_starts_same_bike_only_one_user_succeeds(
    db_conn: asyncpg.Connection,
) -> None:
    pool = await asyncpg.create_pool(dsn=_database_url(), min_size=2, max_size=4)
    try:
        async with pool.acquire() as conn:
            await _ensure_database_setup(conn)

            user_a = cast(
                UUID,
                await conn.fetchval(
                    """
                    INSERT INTO users (email, full_name, status, stored_money_cents, currency)
                    VALUES ($1, 'Concurrent User A', 'active', 1000, 'HKD')
                    RETURNING id
                    """,
                    f"concurrent-a-{uuid4()}@example.com",
                ),
            )
            user_b = cast(
                UUID,
                await conn.fetchval(
                    """
                    INSERT INTO users (email, full_name, status, stored_money_cents, currency)
                    VALUES ($1, 'Concurrent User B', 'active', 1000, 'HKD')
                    RETURNING id
                    """,
                    f"concurrent-b-{uuid4()}@example.com",
                ),
            )
            bike_id = cast(
                UUID,
                await conn.fetchval(
                    """
                    INSERT INTO bikes (bike_code, status)
                    VALUES ($1, 'available')
                    RETURNING id
                    """,
                    f"CONCURRENT-BIKE-{uuid4()}",
                ),
            )
            plan_id = await _create_plan(conn)

        async def _attempt_start(user_id: UUID) -> tuple[str, int | UUID, str | None]:
            try:
                ride = await start_ride(
                    RideStartIn(
                        user_id=user_id,
                        bike_id=bike_id,
                        pricing_plan_id=plan_id,
                        start_latitude=HK_LAT,
                        start_longitude=HK_LNG,
                    ),
                    cast(Any, _RequestStub("/rides/start")),
                    None,
                    pool,
                )
                return ("ok", ride.id, None)
            except HTTPException as exc:
                return ("err", exc.status_code, str(exc.detail))

        result_a, result_b = await asyncio.gather(
            _attempt_start(user_a), _attempt_start(user_b)
        )

        ok_results = [r for r in (result_a, result_b) if r[0] == "ok"]
        err_results = [r for r in (result_a, result_b) if r[0] == "err"]

        assert len(ok_results) == 1
        assert len(err_results) == 1
        assert err_results[0][1] == 409

        async with pool.acquire() as conn:
            active_rides = await conn.fetchval(
                """
                SELECT count(*)
                FROM rides
                WHERE bike_id = $1
                  AND status IN ('starting', 'active', 'ending')
                  AND deleted_at IS NULL
                """,
                bike_id,
            )
        assert active_rides == 1
    finally:
        await pool.close()
