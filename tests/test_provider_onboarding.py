from datetime import datetime, timedelta

from app.models.service import PricingType
from tests.conftest import auth
from tests.helpers import catalog, make_admin, register, verify_email


async def test_provider_onboarding_sees_and_accepts_hair_request(client):
    category_id, service_id = await catalog("Cosmetic", "cosmetic", "Braids", PricingType.FIXED)
    await register(client, "hair-client@example.com")
    await verify_email("hair-client@example.com")
    customer = (await client.post("/auth/login", json={"email": "hair-client@example.com", "password": "password123"})).json()

    provider = await register(client, "hair-pro@example.com", role="PROVIDER", first_name="Nia", last_name="Mokoena")
    jobs_before = await client.get("/api/service-providers/available-jobs", headers=auth(provider["access_token"]))
    assert jobs_before.status_code == 200
    assert jobs_before.json() == []

    await verify_email("hair-pro@example.com")
    saved = await client.put("/api/service-providers/onboarding", json={
        "domains": ["cosmetics"],
        "service_area": "Bryanston",
        "bio": "Braids and cuts",
    }, headers=auth(provider["access_token"]))
    assert saved.status_code == 200, saved.text
    assert saved.json()["service_ids"]

    started = await client.post("/kyc/start", json={"consent": True}, headers=auth(provider["access_token"]))
    assert started.status_code == 200, started.text

    await make_admin("hair-admin@example.com")
    admin = (await client.post("/auth/login", json={"email": "hair-admin@example.com", "password": "password123"})).json()
    decided = await client.post(
        f"/api/admin/providers/{provider['user']['id']}/kyc",
        json={"status": "VERIFIED"},
        headers=auth(admin["access_token"]),
    )
    assert decided.status_code == 200, decided.text

    booking = await client.post("/bookings/", json={
        "service_id": service_id,
        "category_id": category_id,
        "booking_details": {"service_key": "box_braids", "group": "hair"},
        "requested_address": "12 Main Rd, Bryanston",
        "requested_date": (datetime.utcnow() + timedelta(days=1)).isoformat(),
        "requested_time": "10:00",
        "customer_notes": "Knotless please",
    }, headers=auth(customer["access_token"]))
    assert booking.status_code == 200, booking.text

    jobs = await client.get("/api/service-providers/available-jobs", headers=auth(provider["access_token"]))
    assert jobs.status_code == 200, jobs.text
    assert any(row["id"] == booking.json()["id"] for row in jobs.json())

    accepted = await client.post(
        f"/api/service-providers/jobs/{booking.json()['id']}/accept",
        headers=auth(provider["access_token"]),
    )
    assert accepted.status_code == 200, accepted.text

    appointments = await client.get("/api/service-providers/appointments", headers=auth(provider["access_token"]))
    assert appointments.status_code == 200, appointments.text
    assert appointments.json()[0]["serviceName"] == "Box braids"
