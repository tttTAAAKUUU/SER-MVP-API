"""Authenticated driver dashboard API."""
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.config import settings
from app.core.deps import require_roles, require_verified
from app.db.database import get_db
from app.models.driver import (
    DeliveryEvidence, DeliveryJob, DriverEarning, DriverProfile, EarningStatus, JobStatus,
)
from app.models.user import User
from app.services.delivery import (
    ACTION_JOB, accept_job, add_evidence, advance_job, driver_profile, eligible_open_jobs,
    job_payload, reject_job, report_issue,
)

router = APIRouter(prefix="/api/drivers", tags=["drivers"])


class ProfileUpdate(BaseModel):
    phone: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    service_areas: Optional[list[str]] = None
    vehicle_type: Optional[str] = None
    vehicle_make: Optional[str] = None
    vehicle_registration: Optional[str] = None


class AvailabilityBody(BaseModel):
    is_available: bool


class RejectBody(BaseModel):
    reason: Optional[str] = None


class StatusBody(BaseModel):
    new_status: str
    message: Optional[str] = None


class IssueBody(BaseModel):
    reason: str


class SupportBody(BaseModel):
    message: str
    job_id: Optional[int] = None


def _profile_out(user: User, profile: DriverProfile) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "phone": user.phone,
        "is_available": profile.is_available,
        "verification_status": profile.verification_status,
        "service_areas": profile.service_areas or [],
        "vehicle_type": profile.vehicle_type,
        "vehicle_make": profile.vehicle_make,
        "vehicle_registration": profile.vehicle_registration,
        "completed_jobs": profile.completed_jobs or 0,
        "average_rating": profile.average_rating or "0.0",
        "total_ratings": profile.total_ratings or 0,
        "onboarding_complete": profile.onboarding_complete,
        "email_verified": bool(user.email_verified),
    }


async def _own_job(db: AsyncSession, user: User, job_id: int) -> DeliveryJob:
    job = await db.get(DeliveryJob, job_id)
    if not job or job.driver_id != user.id:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/me")
async def me(user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    return _profile_out(user, await driver_profile(db, user.id))


@router.put("/me")
async def update_me(body: ProfileUpdate, user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    profile = await driver_profile(db, user.id)
    if body.phone is not None:
        user.phone = body.phone
    if body.first_name:
        user.first_name = body.first_name
    if body.last_name is not None:
        user.last_name = body.last_name
    if body.service_areas is not None:
        profile.service_areas = [area.strip() for area in body.service_areas if area.strip()]
    if body.vehicle_type is not None:
        profile.vehicle_type = body.vehicle_type
    if body.vehicle_make is not None:
        profile.vehicle_make = body.vehicle_make
    if body.vehicle_registration is not None:
        profile.vehicle_registration = body.vehicle_registration
    profile.onboarding_complete = bool(profile.service_areas) and bool(profile.vehicle_type) and bool(user.phone)
    await db.commit()
    return _profile_out(user, profile)


@router.put("/me/availability")
async def set_availability(body: AvailabilityBody, user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    profile = await driver_profile(db, user.id)
    profile.is_available = body.is_available
    await db.commit()
    return {"is_available": profile.is_available}


@router.get("/dashboard")
async def dashboard(user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    profile = await driver_profile(db, user.id)
    jobs = (await db.execute(select(DeliveryJob).where(DeliveryJob.driver_id == user.id))).scalars().all()
    available = await eligible_open_jobs(db, profile)
    today = datetime.utcnow().date()
    week_start = today - timedelta(days=today.weekday())
    earnings = (await db.execute(select(DriverEarning).where(DriverEarning.driver_id == user.id))).scalars().all()

    def earned_on(day_from, statuses):
        total = Decimal("0")
        for row in earnings:
            stamp = (row.confirmed_at or row.created_at).date()
            if stamp >= day_from and row.status in statuses:
                total += Decimal(row.amount)
        return f"{total:.2f}"

    assigned = [job for job in jobs if job.status not in {JobStatus.COMPLETED.value, JobStatus.CANCELLED.value, JobStatus.LAUNDROMAT_DROPOFF_CONFIRMED.value}]
    active = [job for job in jobs if job.status in ACTION_JOB]
    completed = [job for job in jobs if job.status in {JobStatus.COMPLETED.value, JobStatus.LAUNDROMAT_DROPOFF_CONFIRMED.value}]
    awaiting = [job for job in jobs if job.status in {
        JobStatus.DRIVER_ASSIGNED.value, JobStatus.RETURN_DRIVER_ASSIGNED.value, JobStatus.ISSUE.value,
    }]
    return {
        "available_jobs": len(available),
        "assigned_jobs": len(assigned),
        "active_deliveries": len(active),
        "completed_deliveries": len(completed),
        "today_earnings": earned_on(today, {EarningStatus.CONFIRMED.value, EarningStatus.PAID.value}),
        "weekly_earnings": earned_on(week_start, {EarningStatus.CONFIRMED.value, EarningStatus.PAID.value}),
        "jobs_awaiting_action": len(awaiting),
        "is_available": profile.is_available,
        "verification_status": profile.verification_status,
        "onboarding_complete": profile.onboarding_complete,
    }


@router.get("/jobs/available")
async def available_jobs(user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    profile = await driver_profile(db, user.id)
    jobs = await eligible_open_jobs(db, profile)
    return [await job_payload(db, job, user) for job in jobs]


@router.get("/jobs")
async def my_jobs(user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryJob).where(DeliveryJob.driver_id == user.id).order_by(DeliveryJob.required_at.desc()))
    jobs = result.scalars().all()
    grouped = {"upcoming": [], "active": [], "completed": [], "cancelled": [], "issues": []}
    for job in jobs:
        payload = await job_payload(db, job, user)
        if job.status == JobStatus.ISSUE.value:
            grouped["issues"].append(payload)
        elif job.status == JobStatus.CANCELLED.value:
            grouped["cancelled"].append(payload)
        elif job.status in {JobStatus.COMPLETED.value, JobStatus.LAUNDROMAT_DROPOFF_CONFIRMED.value}:
            grouped["completed"].append(payload)
        elif job.status in {JobStatus.DRIVER_ASSIGNED.value, JobStatus.RETURN_DRIVER_ASSIGNED.value}:
            grouped["upcoming"].append(payload)
        else:
            grouped["active"].append(payload)
    return grouped


@router.get("/jobs/{job_id}")
async def job_detail(job_id: int, user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    job = await db.get(DeliveryJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.driver_id == user.id:
        return await job_payload(db, job, user, detail=True)
    profile = await driver_profile(db, user.id)
    open_jobs = await eligible_open_jobs(db, profile)
    if job.id in {row.id for row in open_jobs}:
        return await job_payload(db, job, user, detail=True)
    raise HTTPException(status_code=404, detail="Job not found")


@router.post("/jobs/{job_id}/accept")
async def accept(job_id: int, user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    require_verified(user)
    job = await accept_job(db, user, job_id)
    return await job_payload(db, job, user, detail=True)


@router.post("/jobs/{job_id}/reject")
async def reject(job_id: int, body: RejectBody, user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    job = await reject_job(db, user, job_id, body.reason)
    return {"id": job.id, "status": job.status}


@router.post("/jobs/{job_id}/status")
async def update_status(job_id: int, body: StatusBody, user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    job = await _own_job(db, user, job_id)
    job = await advance_job(db, user, job, body.new_status, body.message)
    return await job_payload(db, job, user, detail=True)


@router.post("/jobs/{job_id}/evidence")
async def upload_evidence(
    job_id: int,
    kind: str = Form(...),
    bag_count: Optional[int] = Form(None),
    shoe_pair_count: Optional[int] = Form(None),
    notes: Optional[str] = Form(None),
    photo: Optional[UploadFile] = File(None),
    user: User = Depends(require_roles("DRIVER")),
    db: AsyncSession = Depends(get_db),
):
    job = await _own_job(db, user, job_id)
    row = await add_evidence(db, user, job, kind, bag_count, shoe_pair_count, notes, photo)
    return {"id": row.id, "kind": row.kind, "has_photo": bool(row.photo_path), "created_at": row.created_at.isoformat()}


@router.get("/jobs/{job_id}/evidence/{evidence_id}")
async def read_evidence(job_id: int, evidence_id: int, user: User = Depends(require_roles("DRIVER", "ADMIN")), db: AsyncSession = Depends(get_db)):
    row = await db.get(DeliveryEvidence, evidence_id)
    job = await db.get(DeliveryJob, job_id)
    if not row or not job or row.job_id != job.id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    if not user.has_role("ADMIN") and job.driver_id != user.id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    if not row.photo_path or not Path(row.photo_path).is_file():
        raise HTTPException(status_code=404, detail="Photo not found")
    return FileResponse(row.photo_path)


@router.post("/jobs/{job_id}/issue")
async def issue(job_id: int, body: IssueBody, user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    if not body.reason.strip():
        raise HTTPException(status_code=400, detail="Describe the issue")
    job = await _own_job(db, user, job_id)
    job = await report_issue(db, user, job, body.reason.strip())
    return await job_payload(db, job, user, detail=True)


@router.get("/earnings")
async def earnings(user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(DriverEarning).where(DriverEarning.driver_id == user.id).order_by(DriverEarning.created_at.desc()))).scalars().all()
    now = datetime.utcnow()
    today = now.date()
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)

    def total(predicate):
        amount = Decimal("0")
        for row in rows:
            if predicate(row):
                amount += Decimal(row.amount)
        return f"{amount:.2f}"

    confirmed = {EarningStatus.CONFIRMED.value, EarningStatus.PAID.value}
    payouts_live = settings.payment_provider != "mock"
    paid_rows = [row for row in rows if row.status == EarningStatus.PAID.value]
    return {
        "jobs": [{
            "id": row.id, "job_id": row.job_id, "order_id": row.order_id, "amount": row.amount,
            "status": row.status, "adjustment_reason": row.adjustment_reason,
            "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
            "created_at": row.created_at.isoformat(),
        } for row in rows],
        "daily": total(lambda row: (row.confirmed_at or row.created_at).date() == today and row.status in confirmed),
        "weekly": total(lambda row: (row.confirmed_at or row.created_at).date() >= week_start and row.status in confirmed),
        "monthly": total(lambda row: (row.confirmed_at or row.created_at).date() >= month_start and row.status in confirmed),
        "pending": total(lambda row: row.status in {EarningStatus.ESTIMATED.value, EarningStatus.PENDING.value}),
        "confirmed": total(lambda row: row.status == EarningStatus.CONFIRMED.value),
        "paid": total(lambda row: row.status == EarningStatus.PAID.value) if paid_rows else "0.00",
        "adjustments": [{
            "id": row.id, "amount": row.amount, "reason": row.adjustment_reason,
        } for row in rows if row.status == EarningStatus.ADJUSTED.value],
        "payout_history": [{
            "id": row.id, "amount": row.amount, "paid_at": row.paid_at.isoformat() if row.paid_at else None,
        } for row in paid_rows],
        "payouts_available": payouts_live,
        "payout_note": None if payouts_live else "Payouts are not live yet. Confirmed earnings are recorded here and are not marked as paid.",
    }


@router.post("/support")
async def support(body: SupportBody, user: User = Depends(require_roles("DRIVER")), db: AsyncSession = Depends(get_db)):
    if not body.message.strip():
        raise HTTPException(status_code=400, detail="Enter a message")
    if body.job_id:
        job = await _own_job(db, user, body.job_id)
        await report_issue(db, user, job, body.message.strip())
    return {"received": True, "message": "Support has the report."}
