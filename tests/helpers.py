from sqlalchemy.future import select

from app.core.security import hash_password
from app.models.service import PricingType, Service, ServiceCategory
from app.models.user import User, UserRole
from tests.conftest import Session, auth


async def register(client, email, role="CUSTOMER", **extra):
    payload = {
        "email": email,
        "password": "password123",
        "password_confirm": "password123",
        "role": role,
        "first_name": extra.pop("first_name", "Ada"),
        "last_name": extra.pop("last_name", "Lovelace"),
        "phone": "0820000000",
        **extra,
    }
    response = await client.post("/auth/register", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


async def verify_email(email):
    async with Session() as session:
        result = await session.execute(select(User).where(User.email == email))
        user = result.scalar_one()
        user.email_verified = True
        await session.commit()
        return user.id


async def make_admin(email="admin@example.com"):
    async with Session() as session:
        user = User(
            email=email,
            phone="",
            first_name="Admin",
            last_name="User",
            password_hash=hash_password("password123"),
            role=UserRole.ADMIN,
            email_verified=True,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user.id


async def catalog(name, slug, service_name, pricing):
    async with Session() as session:
        category = ServiceCategory(name=name, slug=slug)
        session.add(category)
        await session.flush()
        service = Service(category_id=category.id, name=service_name, pricing_type=pricing, is_active=True)
        session.add(service)
        await session.commit()
        return category.id, service.id
