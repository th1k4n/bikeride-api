from __future__ import annotations

from typing import Any, cast
from uuid import uuid4

import asyncpg
import pytest
from fastapi import HTTPException
from main import (
    create_bike,
    create_user,
    delete_bike,
    delete_user,
    end_ride,
    start_ride,
)
from schemas import BikeCreate, RideEndIn, RideStartIn, UserCreate
from conftest import _PoolFromConn, _RequestStub, _create_plan


@pytest.mark.asyncio
async def test_idempotency_conflict_create_user_different_payload(
    db_tx: asyncpg.Connection,
) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))
    idem_key = f"idem-user-conflict-{uuid4()}"

    await create_user(
        UserCreate(
            email=f"idem-user-a-{uuid4()}@example.com",
            full_name="First Name",
            stored_money_cents=100,
        ),
        cast(Any, _RequestStub("/users")),
        idem_key,
        pool,
    )

    with pytest.raises(HTTPException) as exc:
        await create_user(
            UserCreate(
                email=f"idem-user-b-{uuid4()}@example.com",
                full_name="Second Name",
                stored_money_cents=200,
            ),
            cast(Any, _RequestStub("/users")),
            idem_key,
            pool,
        )
    assert exc.value.status_code == 409
    assert "idempotency key reused" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_idempotency_conflict_create_bike_different_payload(
    db_tx: asyncpg.Connection,
) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))
    idem_key = f"idem-bike-conflict-{uuid4()}"

    await create_bike(
        BikeCreate(bike_code=f"IDEM-BIKE-A-{uuid4()}", model="M1"),
        cast(Any, _RequestStub("/bikes")),
        idem_key,
        pool,
    )

    with pytest.raises(HTTPException) as exc:
        await create_bike(
            BikeCreate(bike_code=f"IDEM-BIKE-B-{uuid4()}", model="M2"),
            cast(Any, _RequestStub("/bikes")),
            idem_key,
            pool,
        )
    assert exc.value.status_code == 409
    assert "idempotency key reused" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_idempotency_conflict_start_ride_different_payload(
    db_tx: asyncpg.Connection,
) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))
    user = await create_user(
        UserCreate(
            email=f"idem-start-user-{uuid4()}@example.com", full_name="Start User"
        ),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    bike_1 = await create_bike(
        BikeCreate(bike_code=f"IDEM-START-BIKE-1-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )
    bike_2 = await create_bike(
        BikeCreate(bike_code=f"IDEM-START-BIKE-2-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )
    plan_id = await _create_plan(db_tx)
    idem_key = f"idem-start-conflict-{uuid4()}"

    await start_ride(
        RideStartIn(
            user_id=user.id,
            bike_id=bike_1.id,
            pricing_plan_id=plan_id,
            start_latitude=22.30,
            start_longitude=114.17,
        ),
        cast(Any, _RequestStub("/rides/start")),
        idem_key,
        pool,
    )

    with pytest.raises(HTTPException) as exc:
        await start_ride(
            RideStartIn(
                user_id=user.id,
                bike_id=bike_2.id,
                pricing_plan_id=plan_id,
                start_latitude=22.30,
                start_longitude=114.17,
            ),
            cast(Any, _RequestStub("/rides/start")),
            idem_key,
            pool,
        )
    assert exc.value.status_code == 409
    assert "idempotency key reused" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_idempotency_conflict_end_ride_different_payload(
    db_tx: asyncpg.Connection,
) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))
    user = await create_user(
        UserCreate(
            email=f"idem-end-user-{uuid4()}@example.com",
            full_name="End User",
            stored_money_cents=3000,
        ),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    bike = await create_bike(
        BikeCreate(bike_code=f"IDEM-END-BIKE-{uuid4()}"),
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
            start_latitude=22.30,
            start_longitude=114.17,
        ),
        cast(Any, _RequestStub("/rides/start")),
        None,
        pool,
    )
    idem_key = f"idem-end-conflict-{uuid4()}"

    await end_ride(
        started.id,
        RideEndIn(end_latitude=22.30, end_longitude=114.17, ended_reason="normal_end"),
        cast(Any, _RequestStub(f"/rides/{started.id}/end")),
        idem_key,
        pool,
    )

    with pytest.raises(HTTPException) as exc:
        await end_ride(
            started.id,
            RideEndIn(end_latitude=35.68, end_longitude=139.69, ended_reason="other"),
            cast(Any, _RequestStub(f"/rides/{started.id}/end")),
            idem_key,
            pool,
        )
    assert exc.value.status_code == 409
    assert "idempotency key reused" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_delete_endpoints_same_key_replay_and_scoped_operation(
    db_tx: asyncpg.Connection,
) -> None:
    pool = cast(Any, _PoolFromConn(db_tx))

    user_1 = await create_user(
        UserCreate(
            email=f"idem-del-user-1-{uuid4()}@example.com", full_name="Delete User 1"
        ),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    user_2 = await create_user(
        UserCreate(
            email=f"idem-del-user-2-{uuid4()}@example.com", full_name="Delete User 2"
        ),
        cast(Any, _RequestStub("/users")),
        None,
        pool,
    )
    bike_1 = await create_bike(
        BikeCreate(bike_code=f"IDEM-DEL-BIKE-1-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )
    bike_2 = await create_bike(
        BikeCreate(bike_code=f"IDEM-DEL-BIKE-2-{uuid4()}"),
        cast(Any, _RequestStub("/bikes")),
        None,
        pool,
    )

    user_key = f"idem-delete-user-{uuid4()}"
    bike_key = f"idem-delete-bike-{uuid4()}"

    await delete_user(
        user_1.id,
        cast(Any, _RequestStub(f"/users/{user_1.id}")),
        user_key,
        pool,
    )
    await delete_user(
        user_1.id,
        cast(Any, _RequestStub(f"/users/{user_1.id}")),
        user_key,
        pool,
    )
    await delete_user(
        user_2.id,
        cast(Any, _RequestStub(f"/users/{user_2.id}")),
        user_key,
        pool,
    )

    await delete_bike(
        bike_1.id,
        cast(Any, _RequestStub(f"/bikes/{bike_1.id}")),
        bike_key,
        pool,
    )
    await delete_bike(
        bike_1.id,
        cast(Any, _RequestStub(f"/bikes/{bike_1.id}")),
        bike_key,
        pool,
    )
    await delete_bike(
        bike_2.id,
        cast(Any, _RequestStub(f"/bikes/{bike_2.id}")),
        bike_key,
        pool,
    )

    status_user_1 = await db_tx.fetchval(
        "SELECT status FROM users WHERE id = $1", user_1.id
    )
    status_user_2 = await db_tx.fetchval(
        "SELECT status FROM users WHERE id = $1", user_2.id
    )
    status_bike_1 = await db_tx.fetchval(
        "SELECT status FROM bikes WHERE id = $1", bike_1.id
    )
    status_bike_2 = await db_tx.fetchval(
        "SELECT status FROM bikes WHERE id = $1", bike_2.id
    )

    assert status_user_1 == "suspended"
    assert status_user_2 == "suspended"
    assert status_bike_1 == "maintenance"
    assert status_bike_2 == "maintenance"
