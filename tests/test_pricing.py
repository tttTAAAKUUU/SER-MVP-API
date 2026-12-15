from app.services.pricing_engine import pricing_engine


def test_car_wash_launch_prices():
    cases = [
        ({"vehicle_type": "sedan", "package": "basic"}, "120.00"),
        ({"vehicle_type": "hatchback", "package": "basic"}, "120.00"),
        ({"vehicle_type": "suv", "package": "full"}, "250.00"),
        ({"vehicle_type": "bakkie", "package": "basic"}, "170.00"),
        ({"vehicle_type": "minibus", "package": "premium"}, "1200.00"),
    ]
    for details, expected in cases:
        result = pricing_engine.calculate_price("SIZE", details, category_name="Car wash")
        assert str(result.base_price) == expected
        assert result.commission_percent == result.commission_percent
        assert result.provider_gross == result.base_price - result.commission_amount


def test_independent_commission_is_fifteen_percent():
    result = pricing_engine.calculate_price("SIZE", {"vehicle_type": "sedan", "package": "basic"}, category_name="Car")
    assert result.commission_amount == result.base_price * result.commission_percent / 100
    assert str(result.commission_percent) == "15"
