# BikeRent API (Take-Home Technical Test)

Async bike ride API service using FastAPI + Uvicorn, PostgreSQL, and Docker-separated services.

> [!TIP]
> The AI Usage Reflection and Optional System Design are stored at [Reflection_Design.md](Reflection_Design.md)

## Services

- `api-service`: Python API (`uv run uvicorn main:app`)
- `db-service`: PostgreSQL 17 with schema and seed initialization

## Quick Start

1. Update environment variables for database and app connections
```bash
cp .env.example .env
```

2. Build and run:
```bash
docker compose up --build
```

3. API docs:
- `https://<bikerent-api>:<app_port>/docs` (default: `localhost:8000/docs`)

## Database SQL files

- Schema: `db/01_schema.sql`
- Seed data: `db/02_seed.sql`

These are mounted into Postgres init directory and run on first DB initialization.

## Project Structure Diagram

```mermaid
flowchart LR
    subgraph py [Python / api-service]
        direction TB
        API["FastAPI App<br>main.py"]
        Schemas[Pydantic Schemas<br>schemas.py]
        Config[Settings / env]
        Tests[Pytest]
    end

    subgraph db [Database / db-service]
        direction LR
        DB[(PostgreSQL)]
        SQL["db/01_schema.sql<br>db/02_seed.sql"]
    end

    Client[Client Apps]

    Client -->|HTTP| API
    API <--> Schemas
    API <--> Config
    API -->|asyncpg pool| DB
    Tests --Unit test--> DB
    Tests --Integration test--> API

    SQL --> DB
```

## Database Relationships (Important Elements)

![Database Schemtics](./img/database_schema.png)
- Red: The core storage of  customer `ride` data and events, with pricing information that applied to the ride
- Pale Orange: the `user` table, all the customer sensitive data and status
- Yellow: The `bikes` and the their locations group, storing bike asset related info
- _Blue: (future implementations) The bike locks informations as locks could be seperated from the bike and the lock control._
- `idempotency_keys`: stores write-operation replay records and prevent dublication of data.

### FK relationships in details
- `users (1) -> (many) rides`: `rides.user_id` references `users.id`
- `bikes (1) -> (many) rides`: `rides.bike_id` references `bikes.id`
- `pricing_plans (1) -> (many) rides`: `rides.pricing_plan_id` references `pricing_plans.id`
- `locations (1) -> (many) bikes`: `bikes.last_known_location_id` references `locations.id`
- `lock_devices (1) -> (many) bikes`: `bikes.lock_device_id` references `lock_devices.id`
- `rides (1) -> (many) ride_events`: `ride_events.ride_id` references `rides.id`
- `rides (1) -> (many) lock_commands`: `lock_commands.ride_id` references `rides.id` (nullable)
- `bikes (1) -> (many) lock_commands`: `lock_commands.bike_id` references `bikes.id`
- `lock_devices (1) -> (many) lock_commands`: `lock_commands.lock_device_id` references `lock_devices.id`
- `idempotency_keys`: stores write-operation replay records keyed by `(operation, idempotency_key)`

## Endpoints

- `GET /health`
- `POST /users`
- `GET /users`
- `DELETE /users/{user_id}` (soft delete)
- `POST /bikes`
- `GET /bikes`
- `DELETE /bikes/{bike_id}` (soft delete)
- `POST /rides/start`
- `POST /rides/{ride_id}/end`
- `GET /ride/{ride_id}`
- `GET /ride/{ride_id}/cost`
----
See API docs for detail usage and samples: `https://<bikerent-api>:<app_port>/docs` 

## Pricing Rules

- Unlock fee: $5 (stored as `500 cent`)
- First 15 minutes: free (grace period)
- After grace period: $1 per 5 minutes, rounding up to $1. (stored as `20 cent` per minute, supporting more precise calculations)
- Daily cap: $25 (`2500 cent`)

The cost endpoint (`GET /ride/{ride_id}/cost`) returns fare details based on the ride duration and the associated pricing plan.

## Idempotency for write endpoints

All write endpoints support `Idempotency-Key` request header:

- `POST /users`
- `DELETE /users/{user_id}`
- `POST /bikes`
- `DELETE /bikes/{bike_id}`
- `POST /rides/start`
- `POST /rides/{ride_id}/end`

Behavior:

- Same `Idempotency-Key` + same payload for the same operation returns the original stored response.
- Same `Idempotency-Key` reused with a different payload returns `409`.
- Idempotency records are stored in `idempotency_keys`.


## Tests and Validations

- Run all tests:

```bash
uv run pytest -q
```

- Run data-model validation tests only:

```bash
uv run pytest tests/test_schemas.py -q
```

- Run database constraint/soft-delete integration tests:

```bash
uv run pytest tests/test_db_validations.py -q
```

Database integration tests default to `postgresql://bikerent:bikerent@localhost:5432/bikerent`.
Override with `TEST_DATABASE_URL` if needed.

## Notes

- Soft delete is enabled with `deleted_at` and active-row queries.
- Ride end debits `users.stored_money_cents` as wallet balance.
- Default currency is `HKD`.
- Seed/sample geography defaults to Hong Kong.
- Ride coordinates outside Hong Kong are flagged; ending a ride outside the region suspends the user.
