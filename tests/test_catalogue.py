"""Catalogue estimates stay server-side, and a booking keeps the price it was given."""
from datetime import datetime, timedelta

from app.models.service import PricingType
from tests.conftest import auth
from tests.helpers import catalog, make_admin, register, verify_email


async def test_estimate_ignores_client_price_and_booking_keeps_snapshot(client):
    estimate = await client.post("/api/pricing/estimate", json={
        "category": "domestic",
        "details": {
            "bedrooms": 3,
            "bathrooms": 2,
            "clean_type": "deep",
            "add_ons": ["oven"],
            "frequency": "fortnightly",
            "total": "1",
        },
    })
    assert estimate.status_code == 200, estimate.text
    assert estimate.json()["service_value"] == "702.15"

    category_id, service_id = await catalog("Domestic", "domestic-snap", "Standard clean", PricingType.SIZE)
    await register(client, "price-cust@example.com")
    await verify_email("price-cust@example.com")
    customer = (await client.post("/auth/login", json={"email": "price-cust@example.com", "password": "password123"})).json()
    created = await client.post("/bookings/", json={
        "service_id": service_id,
        "category_id": category_id,
        "booking_details": {
            "bedrooms": 3,
            "bathrooms": 2,
            "clean_type": "deep",
            "add_ons": ["oven"],
            "frequency": "fortnightly",
            "total": "9",
        },
        "requested_address": "12 Main Rd, Sandton",
        "requested_date": (datetime.utcnow() + timedelta(days=2)).isoformat(),
        "requested_time": "09:00",
    }, headers=auth(customer["access_token"]))
    assert created.status_code == 200, created.text
    booking = created.json()
    assert booking["estimated_price"] == "702.15"
    assert booking["booking_details"]["price_snapshot"]["service_value"] == "702.15"
    assert "total" not in booking["booking_details"]

    await make_admin("price-admin@example.com")
    admin = (await client.post("/auth/login", json={"email": "price-admin@example.com", "password": "password123"})).json()
    catalogue = (await client.get("/api/catalogue")).json()
    catalogue["domestic"]["hourly_rate"] = "200"
    saved = await client.put("/api/admin/pricing", json=catalogue, headers=auth(admin["access_token"]))
    assert saved.status_code == 200, saved.text

    later = await client.post("/api/pricing/estimate", json={
        "category": "domestic",
        "details": {"bedrooms": 3, "bathrooms": 2, "clean_type": "deep", "add_ons": ["oven"], "frequency": "fortnightly"},
    })
    assert later.json()["service_value"] != "702.15"
    fetched = await client.get(f"/bookings/{booking['id']}", headers=auth(customer["access_token"]))
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["booking_details"]["price_snapshot"]["service_value"] == "702.15"
    assert fetched.json()["estimated_price"] == "702.15"
