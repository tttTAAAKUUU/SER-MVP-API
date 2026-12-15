"""Influencer referrals. Commission is not taken from the provider's agreed earnings."""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean
from datetime import datetime

from app.db.database import Base


class Influencer(Base):
    __tablename__ = "influencers"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False, index=True)
    code = Column(String, unique=True, nullable=False, index=True)
    commission_percent = Column(String, default="5")
    click_count = Column(Integer, default=0)
    signup_count = Column(Integer, default=0)
    booking_count = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class ReferralAttribution(Base):
    __tablename__ = "referral_attributions"

    id = Column(Integer, primary_key=True, index=True)
    influencer_id = Column(Integer, ForeignKey("influencers.id"), nullable=False, index=True)
    customer_user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False, index=True)
    code = Column(String, nullable=False)
    expires_at = Column(DateTime, nullable=True)
    reserved_booking_id = Column(Integer, nullable=True)
    consumed_booking_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class ReferralCommission(Base):
    __tablename__ = "referral_commissions"

    id = Column(Integer, primary_key=True, index=True)
    influencer_id = Column(Integer, ForeignKey("influencers.id"), nullable=False, index=True)
    booking_id = Column(Integer, ForeignKey("bookings.id"), nullable=False, index=True)
    payment_id = Column(Integer, ForeignKey("payments.id"), nullable=True)
    amount_cents = Column(Integer, nullable=False)
    status = Column(String(32), default="PENDING", index=True)  # PENDING, EARNED, REVERSED
    created_at = Column(DateTime, default=datetime.utcnow)
