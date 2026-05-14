from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    phone_e164: str | None = Field(default=None, max_length=30)
    stored_money_cents: int = Field(default=0, ge=0)
    currency: str = Field(default="HKD", min_length=3, max_length=3)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    phone_e164: str | None
    status: str
    stored_money_cents: int
    currency: str
    created_at: datetime
    updated_at: datetime


class BikeCreate(BaseModel):
    bike_code: str = Field(min_length=1, max_length=80)
    model: str | None = Field(default=None, max_length=100)
    battery_pct: int | None = Field(default=None, ge=0, le=100)
    last_known_location_id: UUID | None = None


class BikeOut(BaseModel):
    id: UUID
    bike_code: str
    model: str | None
    status: str
    last_known_location_id: UUID | None
    battery_pct: int | None
    created_at: datetime
    updated_at: datetime


class RideStartIn(BaseModel):
    user_id: UUID
    bike_id: UUID
    pricing_plan_id: UUID | None = None
    start_latitude: float | None = Field(default=None, ge=-90, le=90)
    start_longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def validate_start_coordinates_pair(self) -> "RideStartIn":
        has_lat = self.start_latitude is not None
        has_lng = self.start_longitude is not None
        if has_lat != has_lng:
            raise ValueError(
                "start_latitude and start_longitude must be provided together"
            )
        return self


class RideEndIn(BaseModel):
    end_latitude: float | None = Field(default=None, ge=-90, le=90)
    end_longitude: float | None = Field(default=None, ge=-180, le=180)
    ended_reason: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def validate_end_coordinates_pair(self) -> "RideEndIn":
        has_lat = self.end_latitude is not None
        has_lng = self.end_longitude is not None
        if has_lat != has_lng:
            raise ValueError("end_latitude and end_longitude must be provided together")
        return self


class RideOut(BaseModel):
    id: UUID
    user_id: UUID
    bike_id: UUID
    status: str
    pricing_plan_id: UUID
    started_at: datetime | None
    ended_at: datetime | None
    subtotal_cents: int
    total_cents: int
    currency: str
    ended_reason: str | None
    created_at: datetime
    updated_at: datetime


class RideEndOut(BaseModel):
    ride: RideOut
    charged_cents: int
    uncollected_cents: int
    remaining_user_balance_cents: int


class RideCostOut(BaseModel):
    ride_id: UUID
    duration_minutes: int
    fare_cents: int
    currency: str
    unlock_fee_cents: int
    grace_period_minutes: int
    billing_interval_minutes: int
    daily_cap_cents: int | None


def map_ride(record: Mapping[str, Any]) -> RideOut:
    return RideOut(
        id=record["id"],
        user_id=record["user_id"],
        bike_id=record["bike_id"],
        status=record["status"],
        pricing_plan_id=record["pricing_plan_id"],
        started_at=record["started_at"],
        ended_at=record["ended_at"],
        subtotal_cents=record["subtotal_cents"],
        total_cents=record["total_cents"],
        currency=record["currency"],
        ended_reason=record.get("ended_reason"),
        created_at=record["created_at"],
        updated_at=record["updated_at"],
    )
