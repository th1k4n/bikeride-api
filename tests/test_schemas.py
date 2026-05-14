from uuid import uuid4

import pytest
from pydantic import ValidationError

from schemas import BikeCreate, RideEndIn, RideStartIn, UserCreate


def test_user_create_defaults_and_constraints() -> None:
    payload = UserCreate(email="user@example.com", full_name="Test User")
    assert payload.stored_money_cents == 0
    assert payload.currency == "HKD"

    with pytest.raises(ValidationError):
        UserCreate(
            email="user@example.com",
            full_name="Test User",
            stored_money_cents=-1,
        )


def test_bike_create_battery_range_validation() -> None:
    BikeCreate(bike_code="BIKE-100", battery_pct=100)

    with pytest.raises(ValidationError):
        BikeCreate(bike_code="BIKE-100", battery_pct=101)


def test_ride_start_requires_uuid_fields() -> None:
    ride = RideStartIn(user_id=uuid4(), bike_id=uuid4(), pricing_plan_id=uuid4())
    assert ride.user_id
    assert ride.bike_id
    assert ride.pricing_plan_id


def test_ride_start_coordinates_must_be_a_pair() -> None:
    with pytest.raises(ValidationError):
        RideStartIn(
            user_id=uuid4(),
            bike_id=uuid4(),
            pricing_plan_id=uuid4(),
            start_latitude=22.30,
        )


def test_ride_end_coordinates_must_be_a_pair() -> None:
    with pytest.raises(ValidationError):
        RideEndIn(end_longitude=114.17)


def test_ride_coordinate_range_validation() -> None:
    with pytest.raises(ValidationError):
        RideStartIn(
            user_id=uuid4(),
            bike_id=uuid4(),
            pricing_plan_id=uuid4(),
            start_latitude=95.0,
            start_longitude=114.17,
        )

    with pytest.raises(ValidationError):
        RideEndIn(end_latitude=22.30, end_longitude=190.0)
