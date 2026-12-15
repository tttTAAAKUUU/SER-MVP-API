#!/usr/bin/env python3
"""
Initialize database by creating all tables from SQLAlchemy models
"""
import asyncio
from app.db.database import engine, Base
import app.models  # registers every model on Base

async def init_db():
    """Create all tables"""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("✅ Database initialized! Tables created.")

if __name__ == "__main__":
    asyncio.run(init_db())
