from datetime import datetime, timedelta

from tests.conftest import auth
from tests.helpers import make_admin, register, verify_email
from tests.test_drivers import _accept, _customer_order, _partner


async def test_laundry_price_uses_bag_size_and_specialist_needs_quote(client):
    shop, partner_id = await _partner(client)
    await register(client, "price@example.com")
    await verify_email("price@example.com")
    token = (await client.post("/auth/login", json={"email": "price@example.com", "password": "password123"})).json()["access_token"]
    estimate = await client.post("/api/laundry/estimate", json={
        "laundromat_id": partner_id,
        "collection_address": "12 Main Rd, Bryanston",
        "bags": [{"size": "small"}, {"size": "large", "extra_kg": 1}],
        "addons": {"ironing": True, "express": True},
        "shoes": [{"shoe_type": "sneakers", "pairs": 1, "condition": "light"}],
    })
    assert estimate.status_code == 200, estimate.text
    body = estimate.json()
    # 120 + 250 + 25 extra kg + 60*2 ironing + 80 express + 100 shoes
    assert body["laundry"] == "395.00"
    assert body["shoes"] == "100.00"
    assert body["addons"] == "200.00"
    assert body["collection_delivery"] == "0.00"
    assert body["total"] == "695.00"
    quoted = await client.post("/api/laundry/orders", json={
        "laundromat_id": partner_id,
        "collection_address": "12 Main Rd, Bryanston",
        "shoes": [{"shoe_type": "boots", "pairs": 1, "condition": "premium", "specialist": True}],
        "requested_collection_at": (datetime.utcnow() + timedelta(hours=4)).isoformat(),
    }, headers=auth(token))
    assert quoted.status_code == 200, quoted.text
    assert quoted.json()["requires_quote"] is True
    blocked = await client.post(f"/api/laundry/partner/orders/{quoted.json()['id']}", json={"action": "accept"}, headers=auth(shop))
    assert blocked.status_code == 400
    revised = await client.post(
        f"/api/laundry/partner/orders/{quoted.json()['id']}",
        json={"action": "revise_quote", "revised_quote": "320.00"},
        headers=auth(shop),
    )
    assert revised.status_code == 200, revised.text
    approved = await client.post(f"/api/laundry/orders/{quoted.json()['id']}/quote", json={"approve": True}, headers=auth(token))
    assert approved.status_code == 200
    assert approved.json()["agreed_price"] == "320.00"
    await _accept(client, shop, quoted.json()["id"])


async def test_onboarded_partner_is_listed_and_refresh_works(client):
    await register(client, "hidden@example.com", role="BUSINESS", business_name="Hidden Hub", business_location="Bryanston")
    await verify_email("hidden@example.com")
    token = (await client.post("/auth/login", json={"email": "hidden@example.com", "password": "password123"})).json()
    applied = await client.post("/api/laundry/partner", json={"location": "Bryanston"}, headers=auth(token["access_token"]))
    assert applied.status_code == 200, applied.text
    assert applied.json()["laundry_approved"] is True
    partners = await client.get("/api/laundry/partners")
    assert any(row["name"] == "Hidden Hub" for row in partners.json())
    overview = await client.get("/api/laundry/partner/overview", headers=auth(token["access_token"]))
    assert overview.status_code == 200
    assert overview.json()["revenue"] == "0.00"
    refreshed = await client.post("/auth/refresh", json={"refresh_token": token["refresh_token"]})
    assert refreshed.status_code == 200
    assert refreshed.json()["access_token"]
    await make_admin()


async def test_partner_capacity_settings_and_employee_isolation(client):
    from sqlalchemy.future import select
    from app.core.security import hash_password
    from app.models.business import BusinessEmployee
    from app.models.user import User, UserRole
    from tests.conftest import Session

    shop, partner_id = await _partner(client)
    saved = await client.put("/api/laundry/partner/settings", json={
        "laundry_daily_capacity": 1,
        "laundry_areas": ["Bryanston"],
        "laundry_turnaround_hours": 24,
    }, headers=auth(shop))
    assert saved.status_code == 200, saved.text
    token, order = await _customer_order(client, partner_id, "cap@example.com")
    blocked = await client.post("/api/laundry/orders", json={
        "laundromat_id": partner_id,
        "collection_address": "12 Main Rd, Bryanston",
        "bag_count": 1,
        "requested_collection_at": order["requested_collection_at"],
    }, headers=auth(token))
    assert blocked.status_code == 400

    await register(client, "staff@example.com")
    await verify_email("staff@example.com")
    async with Session() as session:
        staff = (await session.execute(select(User).where(User.email == "staff@example.com"))).scalar_one()
        staff.role = UserRole.EMPLOYEE
        staff.password_hash = hash_password("password123")
        session.add(BusinessEmployee(business_id=partner_id, user_id=staff.id, role_name="staff", permissions=["view_bookings"]))
        await session.commit()
    staff_token = (await client.post("/auth/login", json={"email": "staff@example.com", "password": "password123"})).json()["access_token"]
    listed = await client.get("/api/laundry/partner/orders", headers=auth(staff_token))
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == order["id"]
    denied = await client.post(f"/api/laundry/partner/orders/{order['id']}", json={"action": "accept"}, headers=auth(staff_token))
    assert denied.status_code == 403

    other, other_id = await _partner(client, "other-shop@example.com")
    sneak = await client.get(f"/api/laundry/orders/{order['id']}", headers=auth(other))
    assert sneak.status_code == 404
