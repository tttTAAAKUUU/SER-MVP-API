import os

os.environ["SKIP_SCHEMA_SYNC"] = "1"

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.db.database import Base, get_db
from app.main import app

engine = create_async_engine("sqlite+aiosqlite:///./test_sir.db")
Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _override_db():
    async with Session() as session:
        yield session


@pytest.fixture
async def client():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    app.dependency_overrides[get_db] = _override_db
    from app.api.routes import auth as auth_routes
    auth_routes._buckets.clear()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
