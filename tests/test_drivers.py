import asyncio
from datetime import datetime, timedelta
from io import BytesIO

from sqlalchemy.future import select

from app.models.business import Business
from app.models.driver import DriverProfile
from app.models.user import User
from tests.conftest import Session, auth
from tests.helpers import make_admin, register, verify_email

JPEG = b"\xff\xd8\xff\xd9"


async def _driver(client, email, areas=None):
    data = await register(client, email, role="DRIVER", first_name="Dee", last_name="Driver")
    await verify_email(email)
    token = (await client.post("/auth/login", json={"email": email, "password": "password123"})).json()["access_token"]
    await client.put("/api/drivers/me", json={
        "phone": "0820000000",
        "service_areas": areas or ["Bryanston"],
        "vehicle_type": "Car",
        "vehicle_make": "Toyota",
        "vehicle_registration": "CA123456",
    }, headers=auth(token))
    await client.put("/api/drivers/me/availability", json={"is_available": True}, headers=auth(token))
    async with Session() as session:
        user = (await session.execute(select(User).where(User.email == email))).scalar_one()
        profile = (await session.execute(select(DriverProfile).where(DriverProfile.user_id == user.id))).scalar_one()
        profile.verification_status = "VERIFIED"
        await session.commit()
        return token, user.id


async def _partner(client, email="shop@example.com"):
    await register(client, email, role="BUSINESS", business_name="Clean Hub", business_location="Bryanston laundromat")
    await verify_email(email)
    token = (await client.post("/auth/login", json={"email": email, "password": "password123"})).json()["access_token"]
    marked = await client.post("/api/laundry/partner", json={"location": "Bryanston laundromat"}, headers=auth(token))
    assert marked.status_code == 200, marked.text
    await make_admin(f"admin-{email}")
    admin = (await client.post("/auth/login", json={"email": f"admin-{email}", "password": "password123"})).json()["access_token"]
    approved = await client.post(f"/api/admin/businesses/{marked.json()['id']}/laundry-partner", headers=auth(admin))
    assert approved.status_code == 200, approved.text
    return token, marked.json()["id"]


async def _customer_order(client, partner_id, email="cust@example.com"):
    await register(client, email)
    await verify_email(email)
    token = (await client.post("/auth/login", json={"email": email, "password": "password123"})).json()["access_token"]
    created = await client.post("/api/laundry/orders", json={
        "laundromat_id": partner_id,
        "collection_address": "12 Main Rd, Bryanston",
        "bag_count": 2,
        "shoe_pair_count": 1,
        "item_notes": "Whites and takkies",
        "special_instructions": "Gate code 12",
        "requested_collection_at": (datetime.utcnow() + timedelta(hours=3)).isoformat(),
    }, headers=auth(token))
    assert created.status_code == 200, created.text
    return token, created.json()


async def _accept(client, shop_token, order_id):
    accepted = await client.post(f"/api/laundry/partner/orders/{order_id}", json={"action": "accept"}, headers=auth(shop_token))
    assert accepted.status_code == 200, accepted.text
    return accepted.json()


async def _photo(client, token, job_id, kind, bags=None, pairs=None):
    data = {"kind": kind}
    if bags is not None:
        data["bag_count"] = str(bags)
    if pairs is not None:
        data["shoe_pair_count"] = str(pairs)
    response = await client.post(
        f"/api/drivers/jobs/{job_id}/evidence",
        data=data,
        files={"photo": ("bag.jpg", BytesIO(JPEG), "image/jpeg")},
        headers=auth(token),
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _advance(client, token, job_id, status):
    response = await client.post(f"/api/drivers/jobs/{job_id}/status", json={"new_status": status}, headers=auth(token))
    assert response.status_code == 200, response.text
    return response.json()


async def test_driver_laundry_workflow_and_earnings(client):
    shop_token, partner_id = await _partner(client)
    customer_token, order = await _customer_order(client, partner_id)
    await _accept(client, shop_token, order["id"])
    driver_token, driver_id = await _driver(client, "driver@example.com")

    dash = await client.get("/api/drivers/dashboard", headers=auth(driver_token))
    assert dash.status_code == 200
    assert dash.json()["available_jobs"] == 1
    assert dash.json()["today_earnings"] == "0.00"

    jobs = await client.get("/api/drivers/jobs/available", headers=auth(driver_token))
    assert jobs.status_code == 200
    card = jobs.json()[0]
    assert card["collection_location"] == "12 Main Rd, Bryanston"
    assert card["delivery_type"].startswith("Customer to laundromat")
    assert card["expected_earnings"] == "45.00"
    job_id = card["id"]

    accepted = await client.post(f"/api/drivers/jobs/{job_id}/accept", headers=auth(driver_token))
    assert accepted.status_code == 200, accepted.text
    skip = await client.post(f"/api/drivers/jobs/{job_id}/status", json={"new_status": "COLLECTION_CONFIRMED"}, headers=auth(driver_token))
    assert skip.status_code == 400

    await _advance(client, driver_token, job_id, "EN_ROUTE_TO_COLLECTION")
    await _advance(client, driver_token, job_id, "ARRIVED_AT_COLLECTION")
    missing = await client.post(f"/api/drivers/jobs/{job_id}/status", json={"new_status": "COLLECTION_CONFIRMED"}, headers=auth(driver_token))
    assert missing.status_code == 400
    await _photo(client, driver_token, job_id, "COLLECTION", bags=2, pairs=1)
    await _advance(client, driver_token, job_id, "COLLECTION_CONFIRMED")
    await _advance(client, driver_token, job_id, "IN_TRANSIT_TO_LAUNDROMAT")
    await _photo(client, driver_token, job_id, "LAUNDROMAT_DROPOFF")
    await _advance(client, driver_token, job_id, "LAUNDROMAT_DROPOFF_CONFIRMED")

    receipt = await client.post(f"/api/laundry/partner/orders/{order['id']}", json={"action": "confirm_receipt"}, headers=auth(shop_token))
    assert receipt.status_code == 200, receipt.text
    cleaning = await client.post(f"/api/laundry/partner/orders/{order['id']}", json={"action": "start_cleaning"}, headers=auth(shop_token))
    assert cleaning.status_code == 200
    done = await client.post(f"/api/laundry/partner/orders/{order['id']}", json={"action": "complete_cleaning"}, headers=auth(shop_token))
    assert done.status_code == 200, done.text

    mine = await client.get("/api/drivers/jobs", headers=auth(driver_token))
    upcoming = mine.json()["upcoming"]
    assert upcoming, mine.text
    return_id = upcoming[0]["id"]
    assert upcoming[0]["leg"] == "RETURN"
    detail = await client.get(f"/api/laundry/orders/{order['id']}", headers=auth(customer_token))
    assert detail.json()["return_job_id"] == return_id

    await _advance(client, driver_token, return_id, "EN_ROUTE_TO_LAUNDROMAT")
    await _advance(client, driver_token, return_id, "ARRIVED_AT_LAUNDROMAT")
    await _photo(client, driver_token, return_id, "RETURN_COLLECTION", bags=2, pairs=1)
    await _advance(client, driver_token, return_id, "RETURN_COLLECTION_CONFIRMED")
    await _advance(client, driver_token, return_id, "EN_ROUTE_TO_CUSTOMER")
    await _photo(client, driver_token, return_id, "CUSTOMER_DELIVERY")
    await _advance(client, driver_token, return_id, "CUSTOMER_DELIVERY_CONFIRMED")
    finished = await _advance(client, driver_token, return_id, "COMPLETED")
    assert finished["status"] == "COMPLETED"
    delivered = await client.get(f"/api/laundry/orders/{order['id']}", headers=auth(customer_token))
    assert delivered.json()["status"] == "DELIVERED"
    confirmed = await client.post(f"/api/laundry/orders/{order['id']}/confirm", headers=auth(customer_token))
    assert confirmed.status_code == 200
    rated = await client.post(f"/api/laundry/orders/{order['id']}/rate", json={"rating": 5}, headers=auth(customer_token))
    assert rated.status_code == 200

    earnings = await client.get("/api/drivers/earnings", headers=auth(driver_token))
    body = earnings.json()
    assert body["confirmed"] == "90.00"
    assert body["paid"] == "0.00"
    assert body["payouts_available"] is False
    assert body["payout_history"] == []
    dash = await client.get("/api/drivers/dashboard", headers=auth(driver_token))
    assert dash.json()["completed_deliveries"] == 2
    assert dash.json()["today_earnings"] == "90.00"


async def test_concurrent_accept_unavailable_and_cross_driver(client):
    shop_token, partner_id = await _partner(client)
    _, order = await _customer_order(client, partner_id)
    await _accept(client, shop_token, order["id"])
    token_a, id_a = await _driver(client, "a@example.com")
    token_b, id_b = await _driver(client, "b@example.com")
    jobs = (await client.get("/api/drivers/jobs/available", headers=auth(token_a))).json()
    job_id = jobs[0]["id"]

    first, second = await asyncio.gather(
        client.post(f"/api/drivers/jobs/{job_id}/accept", headers=auth(token_a)),
        client.post(f"/api/drivers/jobs/{job_id}/accept", headers=auth(token_b)),
    )
    codes = sorted([first.status_code, second.status_code])
    assert codes == [200, 409]

    winner = token_a if first.status_code == 200 else token_b
    loser = token_b if winner == token_a else token_a
    hidden = await client.get(f"/api/drivers/jobs/{job_id}", headers=auth(loser))
    assert hidden.status_code == 404
    stolen = await client.post(f"/api/drivers/jobs/{job_id}/status", json={"new_status": "EN_ROUTE_TO_COLLECTION"}, headers=auth(loser))
    assert stolen.status_code == 404

    await client.put("/api/drivers/me/availability", json={"is_available": False}, headers=auth(loser))
    blocked = await client.post(f"/api/drivers/jobs/{job_id}/accept", headers=auth(loser))
    assert blocked.status_code in {403, 409}

    customer = await client.get("/api/business/profile", headers=auth(winner))
    assert customer.status_code == 403
    adminish = await client.get("/api/admin/users", headers=auth(winner))
    assert adminish.status_code == 403


async def test_unauthorised_invalid_and_reassignment(client):
    shop_token, partner_id = await _partner(client)
    customer_token, order = await _customer_order(client, partner_id)
    await _accept(client, shop_token, order["id"])
    driver_token, driver_id = await _driver(client, "orig@example.com")
    other_token, other_id = await _driver(client, "other@example.com")
    job_id = (await client.get("/api/drivers/jobs/available", headers=auth(driver_token))).json()[0]["id"]

    anon = await client.get("/api/drivers/dashboard")
    assert anon.status_code == 401
    customer_jobs = await client.get("/api/drivers/jobs/available", headers=auth(customer_token))
    assert customer_jobs.status_code == 403

    await client.post(f"/api/drivers/jobs/{job_id}/accept", headers=auth(driver_token))
    await _advance(client, driver_token, job_id, "EN_ROUTE_TO_COLLECTION")
    await _advance(client, driver_token, job_id, "ARRIVED_AT_COLLECTION")
    await _photo(client, driver_token, job_id, "COLLECTION", bags=2, pairs=1)
    await _advance(client, driver_token, job_id, "COLLECTION_CONFIRMED")
    await _advance(client, driver_token, job_id, "IN_TRANSIT_TO_LAUNDROMAT")
    await _photo(client, driver_token, job_id, "LAUNDROMAT_DROPOFF")
    await _advance(client, driver_token, job_id, "LAUNDROMAT_DROPOFF_CONFIRMED")
    await client.post(f"/api/laundry/partner/orders/{order['id']}", json={"action": "confirm_receipt"}, headers=auth(shop_token))
    await client.post(f"/api/laundry/partner/orders/{order['id']}", json={"action": "start_cleaning"}, headers=auth(shop_token))

    await client.put("/api/drivers/me/availability", json={"is_available": False}, headers=auth(driver_token))
    await client.post(f"/api/laundry/partner/orders/{order['id']}", json={"action": "complete_cleaning"}, headers=auth(shop_token))
    detail = await client.get(f"/api/laundry/orders/{order['id']}", headers=auth(customer_token))
    return_id = detail.json()["return_job_id"]
    jobs = (await client.get(f"/api/laundry/orders/{order['id']}", headers=auth(shop_token))).json()["jobs"]
    return_job = [row for row in jobs if row["id"] == return_id][0]
    assert return_job["status"] == "NEEDS_REASSIGNMENT"

    await make_admin()
    admin_token = (await client.post("/auth/login", json={"email": "admin@example.com", "password": "password123"})).json()["access_token"]
    missing_reason = await client.post(f"/api/admin/laundry/jobs/{return_id}/reassign", json={"driver_id": other_id, "reason": ""}, headers=auth(admin_token))
    assert missing_reason.status_code == 400
    reassigned = await client.post(
        f"/api/admin/laundry/jobs/{return_id}/reassign",
        json={"driver_id": other_id, "reason": "Original driver unavailable"},
        headers=auth(admin_token),
    )
    assert reassigned.status_code == 200, reassigned.text
    assert reassigned.json()["driver_id"] == other_id

    driver_clean = await client.post(f"/api/laundry/partner/orders/{order['id']}", json={"action": "complete_cleaning"}, headers=auth(driver_token))
    assert driver_clean.status_code == 403
    price = await client.put("/api/drivers/me", json={"agreed_price": "1.00"}, headers=auth(other_token))
    assert price.status_code == 200
    order_after = await client.get(f"/api/laundry/orders/{order['id']}", headers=auth(customer_token))
    assert order_after.json()["agreed_price"] == order["agreed_price"]

    issue = await client.post(f"/api/drivers/jobs/{return_id}/issue", json={"reason": "Customer not home"}, headers=auth(other_token))
    assert issue.status_code == 200
    disputed = await client.post(f"/api/laundry/orders/{order['id']}/dispute", json={"reason": "Missing items"}, headers=auth(customer_token))
    assert disputed.status_code == 200
    assert disputed.json()["status"] == "DISPUTED"


async def test_unverified_driver_cannot_accept_and_cannot_edit_verification(client):
    shop_token, partner_id = await _partner(client)
    _, order = await _customer_order(client, partner_id)
    await _accept(client, shop_token, order["id"])
    data = await register(client, "new@example.com", role="DRIVER", first_name="New", last_name="Driver")
    await verify_email("new@example.com")
    token = (await client.post("/auth/login", json={"email": "new@example.com", "password": "password123"})).json()["access_token"]
    await client.put("/api/drivers/me", json={"phone": "0820000000", "service_areas": ["Bryanston"], "vehicle_type": "Bike"}, headers=auth(token))
    await client.put("/api/drivers/me/availability", json={"is_available": True}, headers=auth(token))
    jobs = await client.get("/api/drivers/jobs/available", headers=auth(token))
    assert jobs.json() == []
    me = await client.get("/api/drivers/me", headers=auth(token))
    assert me.json()["verification_status"] == "PENDING"
    sneak = await client.put("/api/drivers/me", json={"verification_status": "VERIFIED"}, headers=auth(token))
    assert sneak.status_code == 200
    me = await client.get("/api/drivers/me", headers=auth(token))
    assert me.json()["verification_status"] == "PENDING"
    assert data["user"]["role"] == "DRIVER"
