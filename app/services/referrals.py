"""Referral attribution, first-booking discount and influencer commission."""
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.config import settings
from app.models.referral import Influencer, ReferralAttribution, ReferralCommission
from app.models.user import User


async def attribute_signup(db: AsyncSession, user: User, code: Optional[str]) -> None:
    if not code:
        return
    result = await db.execute(select(Influencer).where(Influencer.code == code.strip().upper(), Influencer.is_active == True))
    influencer = result.scalar_one_or_none()
    if not influencer or influencer.user_id == user.id:
        return
    owner = await db.get(User, influencer.user_id)
    if owner and owner.email.lower() == user.email.lower():
        return
    existing = await db.execute(select(ReferralAttribution).where(ReferralAttribution.customer_user_id == user.id))
    if existing.scalar_one_or_none():
        return
    db.add(ReferralAttribution(
        influencer_id=influencer.id,
        customer_user_id=user.id,
        code=influencer.code,
        expires_at=datetime.utcnow() + timedelta(days=settings.referral_expire_days),
    ))
    influencer.signup_count = (influencer.signup_count or 0) + 1


async def reserve_discount(db: AsyncSession, customer_id: int, base: Decimal):
    result = await db.execute(select(ReferralAttribution).where(ReferralAttribution.customer_user_id == customer_id))
    attribution = result.scalar_one_or_none()
    if not attribution or attribution.consumed_booking_id or attribution.reserved_booking_id:
        return Decimal("0.00"), None, None
    if attribution.expires_at and attribution.expires_at < datetime.utcnow():
        return Decimal("0.00"), None, None
    percent = Decimal(settings.referral_discount_percent)
    cap = Decimal(settings.referral_discount_cap)
    discount = min((base * percent / Decimal("100")), cap).quantize(Decimal("0.01"))
    return discount, attribution.code, attribution


def schedule_commission(db: AsyncSession, influencer_id: int, booking_id: int, base: Decimal) -> None:
    percent = Decimal(settings.influencer_commission_percent)
    amount = (base * percent / Decimal("100")).quantize(Decimal("0.01"))
    cents = int((amount * 100).to_integral_value())
    if cents <= 0:
        return
    db.add(ReferralCommission(
        influencer_id=influencer_id,
        booking_id=booking_id,
        amount_cents=cents,
        status="PENDING",
    ))
