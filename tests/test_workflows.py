import hashlib
import hmac
import json
from datetime import datetime, timedelta

from sqlalchemy.future import select

from app.core.tokens import hash_secret
from app.models.payment import Payment
from app.models.service import PricingType
from app.models.user import User
from tests.conftest import Session, auth
from tests.helpers import catalog, make_admin, register, verify_email
from tests.test_access import _provider


async def test_payment_webhook_is_idempotent_and_release_can_fail(client):
    category_id, service_id = await catalog("Car", "car-pay", "Wash", PricingType.SIZE)
    await register(client, "pay-cust@example.com")
    await verify_email("pay-cust@example.com")
    customer = (await client.post("/auth/login", json={"email": "pay-cust@example.com", "password": "password123"})).json()
    washer = await _provider(client, "pay-prov@example.com", category_id, service_id)
    created = await client.post("/bookings/", json={
        "service_id": service_id,
        "category_id": category_id,
        "booking_details": {"vehicle_type": "suv", "package": "basic"},
        "requested_address": "9 Oak St",
        "requested_date": (datetime.utcnow() + timedelta(days=1)).isoformat(),
        "requested_time": "12:00",
    }, headers=auth(customer["access_token"]))
    booking_id = created.json()["id"]
    await client.post(f"/bookings/{booking_id}/bid", json={"bid_price": "150.00"}, headers=auth(washer))
    async with Session() as session:
        result = await session.execute(select(User).where(User.email == "pay-prov@example.com"))
        provider = result.scalar_one()
        provider_id = provider.id
    selected = await client.post(f"/bookings/{booking_id}/select-bid/{provider_id}", headers=auth(customer["access_token"]))
    assert selected.status_code == 200, selected.text
    assert selected.json()["payment"]["live"] is False
    assert selected.json()["payment"]["escrow"] is False
    reference = None
    async with Session() as session:
        payment = (await session.execute(select(Payment).where(Payment.booking_id == booking_id))).scalar_one()
        reference = payment.reference
    body = json.dumps({"reference": reference, "event_id": "evt-1", "event_type": "paid"}).encode()
    signature = hmac.new(b"mock-webhook-secret", body, hashlib.sha256).hexdigest()
    headers = {"x-mock-signature": signature, "content-type": "application/json"}
    first = await client.post("/api/payments/webhooks/mock", content=body, headers=headers)
    second = await client.post("/api/payments/webhooks/mock", content=body, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "HELD_IN_ESCROW"
    assert second.json()["duplicate"] is True
    async with Session() as session:
        payment = (await session.execute(select(Payment).where(Payment.booking_id == booking_id))).scalar_one()
        payment.provider_reference = "fail-release"
        payment.status = "RELEASE_REQUESTED"
        await session.commit()
        payment_id = payment.id
    await make_admin()
    admin = (await client.post("/auth/login", json={"email": "admin@example.com", "password": "password123"})).json()
    failed = await client.post(f"/api/payments/{payment_id}/release", headers=auth(admin["access_token"]))
    assert failed.status_code == 502
    async with Session() as session:
        payment = await session.get(Payment, payment_id)
        assert payment.status == "RELEASE_REQUESTED"


async def test_customer_can_open_a_dispute(client):
    category_id, service_id = await catalog("Domestic", "domestic-dispute", "Clean", PricingType.PROVIDER_DEFINED)
    await register(client, "disp@example.com")
    await verify_email("disp@example.com")
    customer = (await client.post("/auth/login", json={"email": "disp@example.com", "password": "password123"})).json()
    provider = await _provider(client, "disp-prov@example.com", category_id, service_id)
    created = await client.post("/bookings/", json={
        "service_id": service_id,
        "category_id": category_id,
        "booking_details": {"provider_set_price": "300"},
        "requested_address": "4 Pine Rd",
        "requested_date": (datetime.utcnow() + timedelta(days=3)).isoformat(),
        "requested_time": "14:00",
    }, headers=auth(customer["access_token"]))
    booking_id = created.json()["id"]
    await client.post(f"/bookings/{booking_id}/bid", json={"bid_price": "300"}, headers=auth(provider))
    async with Session() as session:
        provider_id = (await session.execute(select(User).where(User.email == "disp-prov@example.com"))).scalar_one().id
    await client.post(f"/bookings/{booking_id}/select-bid/{provider_id}", headers=auth(customer["access_token"]))
    async with Session() as session:
        payment = (await session.execute(select(Payment).where(Payment.booking_id == booking_id))).scalar_one()
        body = json.dumps({"reference": payment.reference, "event_id": "evt-d", "event_type": "paid"}).encode()
    signature = hmac.new(b"mock-webhook-secret", body, hashlib.sha256).hexdigest()
    await client.post("/api/payments/webhooks/mock", content=body, headers={"x-mock-signature": signature, "content-type": "application/json"})
    dispute = await client.post(f"/api/payments/bookings/{booking_id}/dispute", json={"reason": "Work was not finished"}, headers=auth(customer["access_token"]))
    assert dispute.status_code == 200, dispute.text
    stranger = await register(client, "stranger@example.com")
    blocked = await client.post(f"/api/payments/bookings/{booking_id}/dispute", json={"reason": "nope"}, headers=auth(stranger["access_token"]))
    assert blocked.status_code == 404


async def test_employee_cannot_join_another_business(client, monkeypatch):
    monkeypatch.setattr("app.api.routes.business.new_secret", lambda: ("invite-token", hash_secret("invite-token")))
    await register(client, "boss@example.com", role="BUSINESS", owner_first_name="Bo", owner_last_name="Owner", business_name="Clean Co")
    await verify_email("boss@example.com")
    boss = (await client.post("/auth/login", json={"email": "boss@example.com", "password": "password123"})).json()
    invited = await client.post("/api/business/employees", json={
        "first_name": "Eve", "last_name": "Worker", "email": "eve@example.com", "role_name": "cleaner",
    }, headers=auth(boss["access_token"]))
    assert invited.status_code == 200, invited.text
    accepted = await client.post("/api/employees/invitations/accept", json={"token": "invite-token", "password": "password123"})
    assert accepted.status_code == 200, accepted.text
    home = await client.get("/api/employees/me", headers=auth(accepted.json()["access_token"]))
    assert home.json()["business_name"] == "Clean Co"
    monkeypatch.setattr("app.api.routes.business.new_secret", lambda: ("invite-two", hash_secret("invite-two")))
    await register(client, "boss2@example.com", role="BUSINESS", owner_first_name="Jo", owner_last_name="Owner", business_name="Other Co")
    await verify_email("boss2@example.com")
    boss2 = (await client.post("/auth/login", json={"email": "boss2@example.com", "password": "password123"})).json()
    await client.post("/api/business/employees", json={
        "first_name": "Eve", "last_name": "Worker", "email": "eve@example.com",
    }, headers=auth(boss2["access_token"]))
    conflict = await client.post("/api/employees/invitations/accept", json={"token": "invite-two", "password": "password123"})
    assert conflict.status_code == 409


async def test_self_referral_is_ignored(client):
    from app.models.referral import Influencer, ReferralAttribution
    from app.services.referrals import attribute_signup
    await register(client, "ref@example.com")
    async with Session() as session:
        user = (await session.execute(select(User).where(User.email == "ref@example.com"))).scalar_one()
        session.add(Influencer(user_id=user.id, code="SELF100"))
        await session.commit()
        await attribute_signup(session, user, "SELF100")
        await session.commit()
        rows = (await session.execute(select(ReferralAttribution))).scalars().all()
        assert rows == []
