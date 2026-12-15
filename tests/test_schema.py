import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, text
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401
from app.db.schema import add_missing_columns


@pytest.mark.asyncio
async def test_adds_columns_missing_from_an_old_users_table(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/old.db")
    meta = MetaData()
    Table(
        "users",
        meta,
        Column("id", Integer, primary_key=True),
        Column("email", String, nullable=False),
        Column("phone", String, nullable=False),
        Column("first_name", String, nullable=False),
        Column("last_name", String, nullable=False),
        Column("password_hash", String, nullable=False),
        Column("role", String, nullable=False),
        Column("is_active", Integer),
        Column("created_at", String),
        Column("updated_at", String),
    )
    async with engine.begin() as conn:
        await conn.run_sync(meta.create_all)
        await conn.run_sync(add_missing_columns)
        rows = await conn.execute(text("PRAGMA table_info(users)"))
        names = {row[1] for row in rows}

    assert "extra_roles" in names
    assert "email_verified" in names
    assert "google_sub" in names
    assert "deletion_requested_at" in names
    assert "is_suspended" in names
    await engine.dispose()
