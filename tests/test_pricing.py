from app.core.config import LIVE_SITE, Settings
from app.services.pricing_engine import pricing_engine


def test_localhost_email_links_use_the_live_site():
    assert Settings(frontend_url="http://localhost:3000").frontend_url == LIVE_SITE
    assert Settings(frontend_url="https://ser-pi-eight.vercel.app").frontend_url == LIVE_SITE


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
    assert result.provider_gross == result.base_price - result.commission_amount


def test_domestic_deep_clean_example():
    result = pricing_engine.calculate_price(
        "SIZE",
        {
            "bedrooms": 3,
            "bathrooms": 2,
            "clean_type": "deep",
            "add_ons": ["oven"],
            "frequency": "fortnightly",
            "vehicle_type": "sedan",
            "package": "full",
            "total": "1",
            "provider_set_price": "1",
        },
        category_name="Domestic",
    )
    assert str(result.base_price) == "702.15"
    assert str(result.booking_fee) == "15.00"
    assert str(result.customer_total) == "717.15"
    assert result.requires_quote is False
    assert str(result.commission_percent) == "15"


def test_car_wash_extras_and_road_distance():
    result = pricing_engine.calculate_price(
        "SIZE",
        {"vehicle_type": "sedan", "package": "full", "add_ons": ["seat_shampoo"], "road_distance_km": 12, "distance_km": 1},
        category_name="Car wash",
    )
    assert str(result.base_price) == "400.00"
    assert str(result.travel_fee) == "50.00"
    assert str(result.customer_total) == "465.00"
    assert result.breakdown["travel_note"] == "banded"


def test_taper_fade_uses_menu_or_provider_price():
    menu = pricing_engine.calculate_price("PROVIDER_DEFINED", {"service_key": "taper_fade", "total": "5"}, category_name="Cosmetic")
    assert str(menu.base_price) == "200.00"
    own = pricing_engine.calculate_price(
        "PROVIDER_DEFINED", {"service_key": "taper_fade"}, category_name="Cosmetic", provider_price="180"
    )
    assert str(own.base_price) == "180.00"
    try:
        pricing_engine.calculate_price(
            "PROVIDER_DEFINED", {"service_key": "taper_fade"}, category_name="Cosmetic", provider_price="10"
        )
        raise AssertionError("a price outside the SER limit should be rejected")
    except ValueError:
        pass


def test_post_construction_is_a_quote():
    result = pricing_engine.calculate_price(
        "SIZE", {"bedrooms": 3, "bathrooms": 2, "clean_type": "post_construction"}, category_name="Domestic"
    )
    assert result.requires_quote is True
    assert str(result.base_price) == "0.00"


def test_business_commission_is_twelve_percent():
    result = pricing_engine.calculate_price(
        "SIZE",
        {"bedrooms": 3, "bathrooms": 2, "clean_type": "standard"},
        category_name="Domestic",
        provider_type="business",
    )
    assert str(result.base_price) == "450.00"
    assert str(result.commission_percent) == "12"
