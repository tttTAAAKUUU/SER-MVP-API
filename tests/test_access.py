from datetime import datetime, timedelta

from sqlalchemy.future import select

from app.models.provider import ProviderProfile, ProviderService, VerificationStatus
from app.models.service import PricingType
from app.models.user import User
from tests.conftest import Session, auth
from tests.helpers import catalog, register, verify_email


async def _provider(client, email, category_id, service_id, verified=True):
    data = await register(client, email, role="PROVIDER", first_name="Pat", last_name="Provider")
    await verify_email(email)
    async with Session() as session:
        result = await session.execute(select(User).where(User.email == email))
        user = result.scalar_one()
        profile = await session.execute(select(ProviderProfile).where(ProviderProfile.user_id == user.id))
        row = profile.scalar_one()
        row.kyc_status = "VERIFIED" if verified else "PENDING"
        row.verification_status = VerificationStatus.VERIFIED if verified else VerificationStatus.PENDING
        session.add(ProviderService(provider_id=row.id, service_id=service_id, price="120", is_active=True))
        await session.commit()
    login = await client.post("/auth/login", json={"email": email, "password": "password123"})
    return login.json()["access_token"]


async def test_customer_cannot_read_another_booking(client):
    owner = await register(client, "owner@example.com")
    await verify_email("owner@example.com")
    other = await register(client, "other@example.com")
    category_id, service_id = await catalog("Domestic", "domestic", "Standard clean", PricingType.SIZE)
    created = await client.post("/bookings/", json={
        "service_id": service_id,
        "category_id": category_id,
        "booking_details": {"bedrooms": 2, "bathrooms": 1, "clean_type": "standard"},
        "requested_address": "1 Rose Ave, Bryanston",
        "requested_date": (datetime.utcnow() + timedelta(days=2)).isoformat(),
        "requested_time": "10:00",
    }, headers=auth((await client.post("/auth/login", json={"email": "owner@example.com", "password": "password123"})).json()["access_token"]))
    assert created.status_code == 200, created.text
    hidden = await client.get(f"/bookings/{created.json()['id']}", headers=auth(other["access_token"]))
    assert hidden.status_code == 404


async def test_hair_provider_does_not_see_car_wash_and_unverified_cannot_bid(client):
    category_id, service_id = await catalog("Car", "car", "Mobile wash", PricingType.SIZE)
    hair_category, hair_service = await catalog("Cosmetic", "cosmetic", "Braids", PricingType.PROVIDER_DEFINED)
    await register(client, "cust@example.com")
    await verify_email("cust@example.com")
    customer = (await client.post("/auth/login", json={"email": "cust@example.com", "password": "password123"})).json()
    created = await client.post("/bookings/", json={
        "service_id": service_id,
        "category_id": category_id,
        "booking_details": {"vehicle_type": "sedan", "package": "basic"},
        "requested_address": "12 Main Rd",
        "requested_date": (datetime.utcnow() + timedelta(days=1)).isoformat(),
        "requested_time": "09:00",
    }, headers=auth(customer["access_token"]))
    assert created.status_code == 200, created.text
    assert created.json()["estimated_price"] == "120.00"
    hair = await _provider(client, "hair@example.com", hair_category, hair_service)
    jobs = await client.get("/api/service-providers/available-jobs", headers=auth(hair))
    assert jobs.status_code == 200
    assert jobs.json() == []
    denied = await client.post(f"/bookings/{created.json()['id']}/bid", json={"bid_price": "120.00"}, headers=auth(hair))
    assert denied.status_code == 403
    washer = await _provider(client, "wash@example.com", category_id, service_id)
    bid = await client.post(
        f"/bookings/{created.json()['id']}/bid",
        json={"bid_price": "120.00", "bid_message": "I can do 11:00", "estimated_duration_minutes": 60},
        headers=auth(washer),
    )
    assert bid.status_code == 200, bid.text
    again = await client.post(f"/bookings/{created.json()['id']}/bid", json={"bid_price": "120.00"}, headers=auth(washer))
    assert again.status_code == 409
