"""Internal SER administration"""
from __future__ import annotations

import secrets

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.deps import require_roles
from app.core.security import hash_password
from app.db.database import get_db
from app.models.booking import Booking
from app.models.business import Business
from app.models.ops import AuditLog, EmailLog, PlatformSetting
from app.models.payment import Payment
from app.models.provider import ProviderProfile
from app.models.referral import Influencer
from app.models.driver import DeliveryJob, DriverProfile
from app.models.user import User, UserRole
from app.services.delivery import assign_job
from app.services.catalogue import get_catalogue, save_catalogue
from app.services.email import send_email
from app.services.payments import payment_service

router = APIRouter(prefix="/api/admin", tags=["admin"])


class KycDecision(BaseModel):
    status: str
    notes: Optional[str] = None


class SettingBody(BaseModel):
    key: str
    value: str


class InfluencerBody(BaseModel):
    email: EmailStr
    first_name: str
    last_name: str
    code: str
    commission_percent: str = "5"


class RefundBody(BaseModel):
    amount_cents: int
    reason: str


class ReassignBody(BaseModel):
    driver_id: int
    reason: str


def _audit(db, actor_id: int, action: str, entity: str, entity_id: str, meta: Optional[dict] = None) -> None:
    db.add(AuditLog(actor_id=actor_id, action=action, entity=entity, entity_id=str(entity_id), meta=meta or {}))


@router.get("/email-logs")
async def email_logs(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(EmailLog).order_by(EmailLog.created_at.desc()).limit(100))
    return [{
        "id": row.id,
        "recipient": row.recipient,
        "template": row.template,
        "status": row.status,
        "attempts": row.attempts,
        "error": row.error,
        "created_at": row.created_at,
    } for row in result.scalars().all()]


@router.get("/users")
async def users(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).order_by(User.created_at.desc()).limit(200))
    return [{
        "id": row.id, "email": row.email, "role": row.role.value, "is_active": row.is_active,
        "is_suspended": row.is_suspended, "email_verified": row.email_verified,
    } for row in result.scalars().all()]


@router.post("/users/{user_id}/suspend")
async def suspend(user_id: int, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    target = await db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    target.is_suspended = True
    _audit(db, actor.id, "suspend_user", "user", user_id)
    await db.commit()
    return {"suspended": True}


@router.get("/providers")
async def providers(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(ProviderProfile).limit(200))
    return [{
        "user_id": row.user_id, "kyc_status": row.kyc_status,
        "verification_status": row.verification_status.value,
    } for row in result.scalars().all()]


@router.post("/providers/{user_id}/kyc")
async def decide_kyc(user_id: int, body: KycDecision, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    allowed = {"VERIFIED", "REJECTED", "UNDER_REVIEW", "SUSPENDED"}
    if body.status not in allowed:
        raise HTTPException(status_code=400, detail="Unsupported verification status")
    result = await db.execute(select(ProviderProfile).where(ProviderProfile.user_id == user_id))
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Provider not found")
    profile.kyc_status = body.status
    if body.status in ("VERIFIED", "REJECTED", "SUSPENDED"):
        profile.verification_status = profile.verification_status.__class__[body.status]
    provider = await db.get(User, user_id)
    _audit(db, actor.id, "kyc_decision", "provider", user_id, {"status": body.status})
    await db.commit()
    if provider:
        template = "kyc_approved" if body.status == "VERIFIED" else "kyc_rejected"
        await send_email(db, provider.email, template, name=provider.first_name, reason=body.notes or "See your dashboard to resubmit.")
    return {"kyc_status": profile.kyc_status}


@router.get("/drivers")
async def drivers(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DriverProfile).limit(200))
    return [{
        "user_id": row.user_id, "verification_status": row.verification_status,
        "is_available": row.is_available, "service_areas": row.service_areas or [],
    } for row in result.scalars().all()]


@router.post("/drivers/{user_id}/verify")
async def verify_driver(user_id: int, body: KycDecision, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    allowed = {"VERIFIED", "REJECTED", "SUSPENDED", "PENDING"}
    if body.status not in allowed:
        raise HTTPException(status_code=400, detail="Unsupported verification status")
    result = await db.execute(select(DriverProfile).where(DriverProfile.user_id == user_id))
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Driver not found")
    profile.verification_status = body.status
    _audit(db, actor.id, "driver_verification", "driver", user_id, {"status": body.status})
    await db.commit()
    return {"verification_status": profile.verification_status}


@router.post("/laundry/jobs/{job_id}/reassign")
async def reassign_job(job_id: int, body: ReassignBody, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    if not body.reason.strip():
        raise HTTPException(status_code=400, detail="A reassignment reason is required")
    job = await db.get(DeliveryJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job = await assign_job(db, actor, job, body.driver_id, body.reason.strip(), "REASSIGNED")
    return {"id": job.id, "driver_id": job.driver_id, "status": job.status}


@router.post("/businesses/{business_id}/laundry-partner")
async def mark_laundry_partner(business_id: int, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    business = await db.get(Business, business_id)
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    business.is_laundry_partner = True
    business.laundry_approved = True
    _audit(db, actor.id, "laundry_partner", "business", business_id)
    await db.commit()
    return {"id": business.id, "is_laundry_partner": True, "laundry_approved": True}


@router.post("/businesses/{business_id}/laundry-suspend")
async def suspend_laundry_partner(business_id: int, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    business = await db.get(Business, business_id)
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    business.laundry_approved = False
    _audit(db, actor.id, "laundry_suspend", "business", business_id)
    await db.commit()
    return {"id": business.id, "laundry_approved": False}


@router.get("/laundry/orders")
async def laundry_orders(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    from app.models.driver import LaundryOrder
    result = await db.execute(select(LaundryOrder).order_by(LaundryOrder.created_at.desc()).limit(200))
    return [{"id": row.id, "status": row.status, "agreed_price": row.agreed_price, "laundromat_id": row.laundromat_id} for row in result.scalars().all()]


@router.get("/laundry/partners")
async def laundry_partners(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Business).where(Business.is_laundry_partner == True))
    return [{"id": row.id, "name": row.name, "laundry_approved": bool(row.laundry_approved), "capacity": row.laundry_daily_capacity} for row in result.scalars().all()]


@router.get("/businesses")
async def businesses(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Business).limit(200))
    return [{"id": row.id, "name": row.name, "owner_user_id": row.owner_user_id, "kyb_status": row.kyb_status} for row in result.scalars().all()]


@router.post("/businesses/{business_id}/kyb")
async def decide_kyb(business_id: int, body: KycDecision, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    business = await db.get(Business, business_id)
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    business.kyb_status = body.status
    _audit(db, actor.id, "kyb_decision", "business", business_id, {"status": body.status})
    await db.commit()
    return {"kyb_status": business.kyb_status}


@router.get("/bookings")
async def bookings(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Booking).order_by(Booking.created_at.desc()).limit(200))
    return [{"id": row.id, "customer_id": row.customer_id, "provider_id": row.provider_id, "status": row.status.value} for row in result.scalars().all()]


@router.get("/payments")
async def payments(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Payment).order_by(Payment.created_at.desc()).limit(200))
    return [{"id": row.id, "booking_id": row.booking_id, "status": row.status, "amount_cents": row.amount_cents, "live": row.live, "escrow": row.escrow, "provider": row.provider} for row in result.scalars().all()]


@router.post("/payments/{payment_id}/refund")
async def refund(payment_id: int, body: RefundBody, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    payment = await db.get(Payment, payment_id)
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")
    record = await payment_service.refund(db, payment, body.amount_cents, body.reason)
    _audit(db, actor.id, "refund", "payment", payment_id, {"amount_cents": body.amount_cents})
    await db.commit()
    return {"id": record.id, "status": record.status}


@router.get("/pricing")
async def get_pricing(user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    return await get_catalogue(db)


@router.put("/pricing")
async def put_pricing(body: dict, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    try:
        saved = await save_catalogue(db, body)
    except (ValueError, KeyError, ArithmeticError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _audit(db, actor.id, "update_pricing", "catalogue", str(saved.get("version")))
    await db.commit()
    return saved


@router.post("/settings")
async def set_setting(body: SettingBody, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(PlatformSetting).where(PlatformSetting.key == body.key))
    setting = result.scalar_one_or_none()
    if setting:
        setting.value = body.value
    else:
        db.add(PlatformSetting(key=body.key, value=body.value))
    _audit(db, actor.id, "update_setting", "setting", body.key)
    await db.commit()
    return {"key": body.key, "value": body.value}


@router.post("/influencers")
async def create_influencer(body: InfluencerBody, actor: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == str(body.email).lower()))
    person = result.scalar_one_or_none()
    if not person:
        person = User(
            email=str(body.email).lower(),
            phone="",
            first_name=body.first_name,
            last_name=body.last_name,
            password_hash=hash_password(secrets.token_urlsafe(18)),
            role=UserRole.CUSTOMER,
            email_verified=True,
        )
        db.add(person)
        await db.flush()
    code = body.code.strip().upper()
    existing = await db.execute(select(Influencer).where((Influencer.user_id == person.id) | (Influencer.code == code)))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Influencer or code already exists")
    influencer = Influencer(user_id=person.id, code=code, commission_percent=body.commission_percent)
    db.add(influencer)
    _audit(db, actor.id, "create_influencer", "influencer", code)
    await db.commit()
    return {"user_id": person.id, "code": code, "url": f"/r/{code}"}
