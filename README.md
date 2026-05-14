# BikeRent API

Async bike ride API service using FastAPI + Uvicorn, PostgreSQL, and Docker-separated services.

## Services

- `api-service`: Python API (`uv run uvicorn main:app`)
- `db-service`: PostgreSQL 17 with schema and seed initialization

## Quick Start

1. Copy env values if you want local overrides:

```bash
cp .env.example .env
```

2. Build and run:

```bash
docker compose up --build
```

3. API docs:

- `http://localhost:8000/docs`

## Database SQL files

- Schema: `db/01_schema.sql`
- Seed data: `db/02_seed.sql`

These are mounted into Postgres init directory and run on first DB initialization.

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
