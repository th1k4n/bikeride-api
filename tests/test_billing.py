from main import calculate_ride_fare_cents


def test_billing_applies_grace_period() -> None:
    fare = calculate_ride_fare_cents(
        duration_minutes=10,
        unlock_fee_cents=500,
        per_minute_cents=20,
        grace_period_minutes=15,
        billing_interval_minutes=5,
        daily_cap_cents=2500,
    )
    assert fare == 500


def test_billing_rounds_up_to_interval() -> None:
    fare = calculate_ride_fare_cents(
        duration_minutes=16,
        unlock_fee_cents=500,
        per_minute_cents=20,
        grace_period_minutes=15,
        billing_interval_minutes=5,
        daily_cap_cents=2500,
    )
    assert fare == 600


def test_billing_charges_multiple_intervals() -> None:
    fare = calculate_ride_fare_cents(
        duration_minutes=30,
        unlock_fee_cents=500,
        per_minute_cents=20,
        grace_period_minutes=15,
        billing_interval_minutes=5,
        daily_cap_cents=2500,
    )
    assert fare == 800


def test_billing_applies_daily_cap() -> None:
    fare = calculate_ride_fare_cents(
        duration_minutes=400,
        unlock_fee_cents=500,
        per_minute_cents=20,
        grace_period_minutes=15,
        billing_interval_minutes=5,
        daily_cap_cents=2500,
    )
    assert fare == 2500


def test_billing_without_cap() -> None:
    fare = calculate_ride_fare_cents(
        duration_minutes=400,
        unlock_fee_cents=500,
        per_minute_cents=20,
        grace_period_minutes=15,
        billing_interval_minutes=5,
        daily_cap_cents=None,
    )
    assert fare > 2500
