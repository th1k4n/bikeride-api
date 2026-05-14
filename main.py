from __future__ import annotations

from contextlib import asynccontextmanager
from uuid import UUID

import asyncpg
from fastapi import Depends, FastAPI, HTTPException, Request, status
from config import settings
from schemas import (
    BikeCreate,
    BikeOut,
    RideEndIn,
    RideEndOut,
    RideOut,
    RideStartIn,
    UserCreate,
    UserOut,
    map_ride,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db_pool = await asyncpg.create_pool(
        dsn=settings.database_url, min_size=1, max_size=10
    )
    try:
        yield
    finally:
        await app.state.db_pool.close()


app = FastAPI(title="BikeRent API", version="0.1.0", lifespan=lifespan)


HONG_KONG_LAT_MIN = 22.15
HONG_KONG_LAT_MAX = 22.57
HONG_KONG_LNG_MIN = 113.83
HONG_KONG_LNG_MAX = 114.50


def get_pool(request: Request) -> asyncpg.Pool:
    return request.app.state.db_pool


def is_hong_kong_coordinate(latitude: float, longitude: float) -> bool:
    return (
        HONG_KONG_LAT_MIN <= latitude <= HONG_KONG_LAT_MAX
        and HONG_KONG_LNG_MIN <= longitude <= HONG_KONG_LNG_MAX
    )


def calculate_ride_fare_cents(
    *,
    duration_minutes: int,
    unlock_fee_cents: int,
    per_minute_cents: int,
    grace_period_minutes: int,
    billing_interval_minutes: int,
    daily_cap_cents: int | None,
) -> int:
    billable_minutes = max(0, duration_minutes - grace_period_minutes)
    billed_intervals = (
        0
        if billable_minutes == 0
        else (billable_minutes + billing_interval_minutes - 1)
        // billing_interval_minutes
    )
    interval_charge_cents = per_minute_cents * billing_interval_minutes
    usage_charge_cents = billed_intervals * interval_charge_cents
    fare_cents = unlock_fee_cents + usage_charge_cents
    if daily_cap_cents is not None:
        fare_cents = min(fare_cents, daily_cap_cents)
    return fare_cents


@app.get("/health")
async def health(pool: asyncpg.Pool = Depends(get_pool)) -> dict[str, str]:
    async with pool.acquire() as conn:
        await conn.fetchval("SELECT 1")
    return {"status": "ok"}


@app.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate, pool: asyncpg.Pool = Depends(get_pool)
) -> UserOut:
    async with pool.acquire() as conn:
        try:
            row = await conn.fetchrow(
                """
                INSERT INTO users (email, phone_e164, full_name, status, stored_money_cents, currency)
                VALUES ($1, $2, $3, 'active', $4, UPPER($5))
                RETURNING id, email, full_name, phone_e164, status, stored_money_cents, currency, created_at, updated_at
                """,
                payload.email,
                payload.phone_e164,
                payload.full_name,
                payload.stored_money_cents,
                payload.currency,
            )
        except asyncpg.UniqueViolationError as exc:
            raise HTTPException(
                status_code=409, detail="email or phone already exists"
            ) from exc

    return UserOut.model_validate(dict(row))


@app.get("/users", response_model=list[UserOut])
async def list_users(
    limit: int = 50,
    offset: int = 0,
    pool: asyncpg.Pool = Depends(get_pool),
) -> list[UserOut]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, email, full_name, phone_e164, status, stored_money_cents, currency, created_at, updated_at
            FROM users
            WHERE deleted_at IS NULL
            ORDER BY created_at DESC
            LIMIT $1 OFFSET $2
            """,
            limit,
            offset,
        )
    return [UserOut.model_validate(dict(row)) for row in rows]


@app.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(user_id: UUID, pool: asyncpg.Pool = Depends(get_pool)) -> None:
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE users
            SET status = 'suspended', deleted_at = now(), updated_at = now()
            WHERE id = $1 AND deleted_at IS NULL
            """,
            user_id,
        )

    if result.endswith("0"):
        raise HTTPException(status_code=404, detail="user not found")


@app.post("/bikes", response_model=BikeOut, status_code=status.HTTP_201_CREATED)
async def create_bike(
    payload: BikeCreate, pool: asyncpg.Pool = Depends(get_pool)
) -> BikeOut:
    async with pool.acquire() as conn:
        try:
            row = await conn.fetchrow(
                """
                INSERT INTO bikes (bike_code, model, status, last_known_location_id, battery_pct)
                VALUES ($1, $2, 'available', $3, $4)
                RETURNING id, bike_code, model, status, last_known_location_id, battery_pct, created_at, updated_at
                """,
                payload.bike_code,
                payload.model,
                payload.last_known_location_id,
                payload.battery_pct,
            )
        except asyncpg.UniqueViolationError as exc:
            raise HTTPException(
                status_code=409, detail="bike_code already exists"
            ) from exc
        except asyncpg.ForeignKeyViolationError as exc:
            raise HTTPException(status_code=400, detail="invalid location id") from exc

    return BikeOut(**dict(row))


@app.get("/bikes", response_model=list[BikeOut])
async def list_bikes(
    limit: int = 50,
    offset: int = 0,
    pool: asyncpg.Pool = Depends(get_pool),
) -> list[BikeOut]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, bike_code, model, status, last_known_location_id, battery_pct, created_at, updated_at
            FROM bikes
            WHERE deleted_at IS NULL
            ORDER BY created_at DESC
            LIMIT $1 OFFSET $2
            """,
            limit,
            offset,
        )
    return [BikeOut(**dict(row)) for row in rows]


@app.delete("/bikes/{bike_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bike(bike_id: UUID, pool: asyncpg.Pool = Depends(get_pool)) -> None:
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE bikes
            SET status = 'maintenance', deleted_at = now(), updated_at = now()
            WHERE id = $1 AND deleted_at IS NULL
            """,
            bike_id,
        )

    if result.endswith("0"):
        raise HTTPException(status_code=404, detail="bike not found")


@app.post("/rides/start", response_model=RideOut, status_code=status.HTTP_201_CREATED)
async def start_ride(
    payload: RideStartIn, pool: asyncpg.Pool = Depends(get_pool)
) -> RideOut:
    async with pool.acquire() as conn:
        async with conn.transaction():
            user = await conn.fetchrow(
                """
                SELECT id
                FROM users
                WHERE id = $1 AND status = 'active' AND deleted_at IS NULL
                FOR UPDATE
                """,
                payload.user_id,
            )
            if not user:
                raise HTTPException(status_code=404, detail="active user not found")

            bike = await conn.fetchrow(
                """
                SELECT id, status
                FROM bikes
                WHERE id = $1 AND deleted_at IS NULL
                FOR UPDATE
                """,
                payload.bike_id,
            )
            if not bike or bike["status"] != "available":
                raise HTTPException(status_code=409, detail="bike unavailable")

            if payload.pricing_plan_id is not None:
                plan = await conn.fetchrow(
                    """
                    SELECT id
                    FROM pricing_plans
                    WHERE id = $1 AND is_active = TRUE AND deleted_at IS NULL
                    """,
                    payload.pricing_plan_id,
                )
            else:
                plan = await conn.fetchrow(
                    """
                    SELECT id
                    FROM pricing_plans
                    WHERE is_active = TRUE AND deleted_at IS NULL
                    ORDER BY created_at ASC
                    LIMIT 1
                    """
                )

            if not plan:
                raise HTTPException(status_code=404, detail="pricing plan not found")

            existing_user_ride = await conn.fetchval(
                """
                SELECT id FROM rides
                WHERE user_id = $1
                  AND status IN ('starting','active','ending')
                  AND deleted_at IS NULL
                """,
                payload.user_id,
            )
            if existing_user_ride:
                raise HTTPException(
                    status_code=409, detail="user already has an active ride"
                )

            existing_bike_ride = await conn.fetchval(
                """
                SELECT id FROM rides
                WHERE bike_id = $1
                  AND status IN ('starting','active','ending')
                  AND deleted_at IS NULL
                """,
                payload.bike_id,
            )
            if existing_bike_ride:
                raise HTTPException(
                    status_code=409, detail="bike already has an active ride"
                )

            if (
                payload.start_latitude is not None
                and payload.start_longitude is not None
            ):
                if not is_hong_kong_coordinate(
                    payload.start_latitude, payload.start_longitude
                ):
                    raise HTTPException(
                        status_code=422,
                        detail="start coordinates are outside Hong Kong region",
                    )

            ride = await conn.fetchrow(
                """
                INSERT INTO rides (
                    user_id, bike_id, status, started_at, start_latitude,
                    start_longitude, pricing_plan_id, subtotal_cents, total_cents, currency
                )
                VALUES ($1, $2, 'active', now(), $3, $4, $5, 0, 0, 'HKD')
                RETURNING id, user_id, bike_id, status, pricing_plan_id, started_at, ended_at,
                          subtotal_cents, total_cents, currency, ended_reason, created_at, updated_at
                """,
                payload.user_id,
                payload.bike_id,
                payload.start_latitude,
                payload.start_longitude,
                plan["id"],
            )

            await conn.execute(
                """
                UPDATE bikes SET status = 'in_use', updated_at = now()
                WHERE id = $1
                """,
                payload.bike_id,
            )

            await conn.execute(
                """
                INSERT INTO ride_events (ride_id, event_type, payload_json)
                VALUES ($1, 'ride_started', jsonb_build_object('source', 'api'))
                """,
                ride["id"],
            )

    return map_ride(ride)


@app.post("/rides/{ride_id}/end", response_model=RideEndOut)
async def end_ride(
    ride_id: UUID,
    payload: RideEndIn,
    pool: asyncpg.Pool = Depends(get_pool),
) -> RideEndOut:
    async with pool.acquire() as conn:
        async with conn.transaction():
            ride = await conn.fetchrow(
                """
                SELECT id, user_id, bike_id, pricing_plan_id, started_at
                FROM rides
                WHERE id = $1 AND status = 'active' AND deleted_at IS NULL
                FOR UPDATE
                """,
                ride_id,
            )
            if not ride:
                raise HTTPException(status_code=404, detail="active ride not found")

            plan = await conn.fetchrow(
                """
                SELECT
                    unlock_fee_cents,
                    per_minute_cents,
                    grace_period_minutes,
                    billing_interval_minutes,
                    daily_cap_cents,
                    currency
                FROM pricing_plans
                WHERE id = $1 AND deleted_at IS NULL
                """,
                ride["pricing_plan_id"],
            )
            if not plan:
                raise HTTPException(status_code=404, detail="pricing plan not found")

            user = await conn.fetchrow(
                """
                SELECT id, stored_money_cents
                FROM users
                WHERE id = $1 AND deleted_at IS NULL
                FOR UPDATE
                """,
                ride["user_id"],
            )
            if not user:
                raise HTTPException(status_code=404, detail="user not found")

            duration_minutes = await conn.fetchval(
                """
                SELECT GREATEST(1, CEIL(EXTRACT(EPOCH FROM (now() - $1::timestamptz)) / 60.0)::int)
                """,
                ride["started_at"],
            )
            fare = calculate_ride_fare_cents(
                duration_minutes=duration_minutes,
                unlock_fee_cents=plan["unlock_fee_cents"],
                per_minute_cents=plan["per_minute_cents"],
                grace_period_minutes=plan["grace_period_minutes"],
                billing_interval_minutes=plan["billing_interval_minutes"],
                daily_cap_cents=plan["daily_cap_cents"],
            )
            charged = min(user["stored_money_cents"], fare)
            uncollected = fare - charged
            remaining = user["stored_money_cents"] - charged
            ended_reason = payload.ended_reason
            ended_outside_hk = False

            if payload.end_latitude is not None and payload.end_longitude is not None:
                ended_outside_hk = not is_hong_kong_coordinate(
                    payload.end_latitude, payload.end_longitude
                )
                if ended_outside_hk:
                    ended_reason = "outside_hong_kong_region"

            await conn.execute(
                """
                UPDATE users
                SET stored_money_cents = $2,
                    status = CASE WHEN $3 THEN 'suspended' ELSE status END,
                    updated_at = now()
                WHERE id = $1
                """,
                user["id"],
                remaining,
                ended_outside_hk,
            )

            ride_out = await conn.fetchrow(
                """
                UPDATE rides
                SET status = 'completed',
                    ended_at = now(),
                    end_latitude = $2,
                    end_longitude = $3,
                    subtotal_cents = $4,
                    total_cents = $4,
                    currency = $5,
                    ended_reason = $6,
                    updated_at = now()
                WHERE id = $1
                RETURNING id, user_id, bike_id, status, pricing_plan_id, started_at, ended_at,
                          subtotal_cents, total_cents, currency, ended_reason, created_at, updated_at
                """,
                ride_id,
                payload.end_latitude,
                payload.end_longitude,
                fare,
                plan["currency"],
                ended_reason,
            )

            await conn.execute(
                """
                UPDATE bikes SET status = 'available', updated_at = now()
                WHERE id = $1
                """,
                ride["bike_id"],
            )

            await conn.execute(
                """
                INSERT INTO ride_events (ride_id, event_type, payload_json)
                VALUES (
                    $1,
                    'ride_ended',
                    jsonb_build_object('charged_cents', $2::int, 'uncollected_cents', $3::int)
                )
                """,
                ride_id,
                charged,
                uncollected,
            )

            if ended_outside_hk:
                await conn.execute(
                    """
                    INSERT INTO ride_events (ride_id, event_type, payload_json)
                    VALUES (
                        $1,
                        'ride_flagged_out_of_region',
                        jsonb_build_object('region', 'hong_kong', 'action', 'user_suspended')
                    )
                    """,
                    ride_id,
                )

    return RideEndOut(
        ride=map_ride(ride_out),
        charged_cents=charged,
        uncollected_cents=uncollected,
        remaining_user_balance_cents=remaining,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app", host=settings.app_host, port=settings.app_port, reload=False
    )
