"""Public referral clicks and influencer dashboard"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.deps import get_current_user
from app.db.database import get_db
from app.models.referral import Influencer, ReferralCommission
from app.models.user import User

router = APIRouter(prefix="/api/referrals", tags=["referrals"])


@router.post("/click/{code}")
async def click(code: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Influencer).where(Influencer.code == code.strip().upper(), Influencer.is_active == True))
    influencer = result.scalar_one_or_none()
    if not influencer:
        raise HTTPException(status_code=404, detail="Referral code not found")
    influencer.click_count = (influencer.click_count or 0) + 1
    await db.commit()
    return {"code": influencer.code}


@router.get("/me")
async def dashboard(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Influencer).where(Influencer.user_id == user.id))
    influencer = result.scalar_one_or_none()
    if not influencer:
        raise HTTPException(status_code=404, detail="Influencer account not found")
    commissions = await db.execute(select(ReferralCommission).where(ReferralCommission.influencer_id == influencer.id))
    rows = commissions.scalars().all()
    earned = sum(row.amount_cents for row in rows if row.status == "EARNED")
    pending = sum(row.amount_cents for row in rows if row.status == "PENDING")
    return {
        "code": influencer.code,
        "url": f"/r/{influencer.code}",
        "clicks": influencer.click_count,
        "signups": influencer.signup_count,
        "bookings": influencer.booking_count,
        "earned_cents": earned,
        "pending_cents": pending,
        "commission_percent": influencer.commission_percent,
    }
