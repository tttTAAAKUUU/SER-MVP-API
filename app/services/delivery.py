"""Laundry delivery assignment, status transitions, evidence and earnings."""
from __future__ import annotations

import math
import secrets
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, UploadFile
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.config import settings
from app.models.business import Business, BusinessEmployee
from app.models.driver import (
    DeliveryEvidence, DeliveryJob, DriverEarning, DriverProfile, DriverVerification,
    EarningStatus, JobAssignment, JobLeg, JobStatus, JobStatusHistory, LaundryOrder,
    LaundryOrderStatus,
)
from app.models.ops import AuditLog
from app.models.user import User
from app.services.catalogue import get_catalogue
from app.services.laundry_pricing import price_laundry

UPLOAD_DIR = Path("uploads/delivery")
ALLOWED_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}

COLLECTION_NEXT = {
    JobStatus.DRIVER_ASSIGNED.value: {JobStatus.EN_ROUTE_TO_COLLECTION.value},
    JobStatus.EN_ROUTE_TO_COLLECTION.value: {JobStatus.ARRIVED_AT_COLLECTION.value},
    JobStatus.ARRIVED_AT_COLLECTION.value: {JobStatus.COLLECTION_CONFIRMED.value},
    JobStatus.COLLECTION_CONFIRMED.value: {JobStatus.IN_TRANSIT_TO_LAUNDROMAT.value},
    JobStatus.IN_TRANSIT_TO_LAUNDROMAT.value: {JobStatus.LAUNDROMAT_DROPOFF_CONFIRMED.value},
}
RETURN_NEXT = {
    JobStatus.RETURN_DRIVER_ASSIGNED.value: {JobStatus.EN_ROUTE_TO_LAUNDROMAT.value},
    JobStatus.EN_ROUTE_TO_LAUNDROMAT.value: {JobStatus.ARRIVED_AT_LAUNDROMAT.value},
    JobStatus.ARRIVED_AT_LAUNDROMAT.value: {JobStatus.RETURN_COLLECTION_CONFIRMED.value},
    JobStatus.RETURN_COLLECTION_CONFIRMED.value: {JobStatus.EN_ROUTE_TO_CUSTOMER.value},
    JobStatus.EN_ROUTE_TO_CUSTOMER.value: {JobStatus.CUSTOMER_DELIVERY_CONFIRMED.value},
    JobStatus.CUSTOMER_DELIVERY_CONFIRMED.value: {JobStatus.COMPLETED.value},
}
EVIDENCE_REQUIRED = {
    JobStatus.COLLECTION_CONFIRMED.value: "COLLECTION",
    JobStatus.LAUNDROMAT_DROPOFF_CONFIRMED.value: "LAUNDROMAT_DROPOFF",
    JobStatus.RETURN_COLLECTION_CONFIRMED.value: "RETURN_COLLECTION",
    JobStatus.CUSTOMER_DELIVERY_CONFIRMED.value: "CUSTOMER_DELIVERY",
}
ACTIVE_JOB = {
    JobStatus.DRIVER_ASSIGNED.value, JobStatus.EN_ROUTE_TO_COLLECTION.value,
    JobStatus.ARRIVED_AT_COLLECTION.value, JobStatus.COLLECTION_CONFIRMED.value,
    JobStatus.IN_TRANSIT_TO_LAUNDROMAT.value, JobStatus.RETURN_DRIVER_ASSIGNED.value,
    JobStatus.EN_ROUTE_TO_LAUNDROMAT.value, JobStatus.ARRIVED_AT_LAUNDROMAT.value,
    JobStatus.RETURN_COLLECTION_CONFIRMED.value, JobStatus.EN_ROUTE_TO_CUSTOMER.value,
    JobStatus.CUSTOMER_DELIVERY_CONFIRMED.value,
}
ACTION_JOB = ACTIVE_JOB | {JobStatus.LAUNDROMAT_DROPOFF_CONFIRMED.value, JobStatus.ISSUE.value}


def money(value) -> str:
    return f"{Decimal(str(value)):.2f}"


OPS_ROLES = {"owner", "manager", "operations manager", "operations_manager", "ops manager"}


async def staff_shop(db: AsyncSession, user: User, operate: bool = False) -> Business:
    if user.has_role("BUSINESS"):
        result = await db.execute(select(Business).where(Business.owner_user_id == user.id))
        shop = result.scalar_one_or_none()
        if shop:
            return shop
    if user.has_role("EMPLOYEE"):
        member = (await db.execute(select(BusinessEmployee).where(BusinessEmployee.user_id == user.id, BusinessEmployee.is_active == True))).scalar_one_or_none()
        if member:
            shop = await db.get(Business, member.business_id)
            if shop:
                role = (member.role_name or "employee").strip().lower()
                if operate and role not in OPS_ROLES:
                    raise HTTPException(status_code=403, detail="You cannot update laundry orders")
                return shop
    raise HTTPException(status_code=404, detail="Business not found")


async def trip_km(lat1, lon1, lat2, lon2) -> tuple[Optional[float], bool]:
    straight = haversine_km(lat1, lon1, lat2, lon2)
    if settings.routing_api_url and straight is not None:
        try:
            import httpx
            headers = {"Authorization": f"Bearer {settings.routing_api_key}"} if settings.routing_api_key else {}
            async with httpx.AsyncClient(timeout=8) as client:
                response = await client.get(settings.routing_api_url, params={
                    "from_lat": lat1, "from_lon": lon1, "to_lat": lat2, "to_lon": lon2,
                }, headers=headers)
            data = response.json() if response.status_code < 400 else {}
            km = data.get("distance_km") or data.get("km")
            if km is not None:
                return float(km), True
        except Exception:
            pass
    if straight is None:
        return None, False
    return float(straight) * 1.3, False


def haversine_km(lat1, lon1, lat2, lon2) -> Optional[float]:
    try:
        p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
        dlat = p2 - p1
        dlon = math.radians(float(lon2) - float(lon1))
    except (TypeError, ValueError):
        return None
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return round(6371 * 2 * math.asin(math.sqrt(a)), 2)


def estimate_trip(job: DeliveryJob) -> None:
    km = haversine_km(job.collection_latitude, job.collection_longitude, job.dropoff_latitude, job.dropoff_longitude)
    if km is None:
        job.estimated_distance_km = None
        job.estimated_duration_min = None
        return
    job.estimated_distance_km = f"{km:.2f}"
    job.estimated_duration_min = max(8, int(round(km / 25 * 60)))


async def driver_profile(db: AsyncSession, user_id: int) -> DriverProfile:
    result = await db.execute(select(DriverProfile).where(DriverProfile.user_id == user_id))
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Driver profile not found")
    return profile


def area_ok(profile: DriverProfile, address: str) -> bool:
    areas = [str(area).strip().lower() for area in (profile.service_areas or []) if str(area).strip()]
    if not areas:
        return False
    haystack = (address or "").lower()
    return any(area in haystack for area in areas)


async def rejected_job_ids(db: AsyncSession, driver_id: int) -> set[int]:
    result = await db.execute(
        select(JobAssignment.job_id).where(JobAssignment.driver_id == driver_id, JobAssignment.action == "REJECTED")
    )
    return {row[0] for row in result.all()}


def record_history(db, job: DeliveryJob, previous: str, new: str, actor: User, role: str, message: Optional[str] = None) -> None:
    db.add(JobStatusHistory(
        job_id=job.id, previous_status=previous, new_status=new,
        actor_id=actor.id, actor_role=role, message=message,
    ))
    db.add(AuditLog(actor_id=actor.id, action="job_status", entity="delivery_job", entity_id=str(job.id), meta={"from": previous, "to": new}))


async def save_photo(upload: Optional[UploadFile]) -> Optional[str]:
    if upload is None or not upload.filename:
        return None
    content_type = (upload.content_type or "").lower()
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=400, detail="Photo must be a JPEG, PNG or WebP image")
    data = await upload.read()
    if not data:
        raise HTTPException(status_code=400, detail="Photo file is empty")
    if len(data) > settings.delivery_upload_max_bytes:
        raise HTTPException(status_code=400, detail="Photo must be 5MB or smaller")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(16)}{ALLOWED_TYPES[content_type]}"
    path = UPLOAD_DIR / name
    path.write_bytes(data)
    return str(path)


async def evidence_for(db: AsyncSession, job_id: int, kind: str) -> Optional[DeliveryEvidence]:
    result = await db.execute(
        select(DeliveryEvidence).where(DeliveryEvidence.job_id == job_id, DeliveryEvidence.kind == kind)
        .order_by(DeliveryEvidence.created_at.desc())
    )
    return result.scalars().first()


async def create_order(db: AsyncSession, customer: User, payload: dict) -> LaundryOrder:
    laundromat = await db.get(Business, payload["laundromat_id"])
    if not laundromat or not laundromat.is_laundry_partner or not laundromat.laundry_approved:
        raise HTTPException(status_code=400, detail="Choose an approved laundry partner")
    areas = [str(area).strip().lower() for area in (laundromat.laundry_areas or []) if str(area).strip()]
    if areas and not any(area in payload["collection_address"].lower() for area in areas):
        raise HTTPException(status_code=400, detail="That partner does not cover this address")
    today = datetime.utcnow().date()
    existing = await db.execute(select(LaundryOrder).where(LaundryOrder.laundromat_id == laundromat.id))
    used = sum(1 for row in existing.scalars().all() if row.created_at and row.created_at.date() == today and row.status not in {LaundryOrderStatus.CANCELLED.value, LaundryOrderStatus.DISPUTED.value})
    if used >= (laundromat.laundry_daily_capacity or 40):
        raise HTTPException(status_code=400, detail="That partner is at capacity today")
    catalogue = await get_catalogue(db)
    km, routed = await trip_km(payload.get("collection_latitude"), payload.get("collection_longitude"), laundromat.laundry_latitude, laundromat.laundry_longitude)
    try:
        priced = price_laundry(
            catalogue, payload, km, laundromat.laundry_prices or {},
            road=km is not None,
            distance_source=("routing_api" if routed else "straight_line_x_1.3") if km is not None else "unavailable",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    status = LaundryOrderStatus.AWAITING_QUOTE.value if priced["requires_quote"] else LaundryOrderStatus.REQUESTED.value
    order = LaundryOrder(
        customer_id=customer.id,
        laundromat_id=laundromat.id,
        status=status,
        collection_address=payload["collection_address"],
        collection_latitude=payload.get("collection_latitude"),
        collection_longitude=payload.get("collection_longitude"),
        laundromat_address=laundromat.location or laundromat.name,
        laundromat_latitude=laundromat.laundry_latitude,
        laundromat_longitude=laundromat.laundry_longitude,
        bag_count=priced["bag_count"],
        shoe_pair_count=priced["shoe_pair_count"],
        bags=priced["bag_lines"],
        shoes=priced["shoe_lines"],
        addons=priced["addons_selected"],
        price_breakdown=priced,
        turnaround_hours=payload.get("turnaround_hours") or laundromat.laundry_turnaround_hours or 48,
        item_notes=payload.get("item_notes"),
        special_instructions=payload.get("special_instructions"),
        requested_collection_at=payload["requested_collection_at"],
        agreed_price=priced["total"],
        requires_quote=priced["requires_quote"],
        quote_status="PENDING" if priced["requires_quote"] else "AGREED",
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)
    return order


async def open_collection_job(db: AsyncSession, order: LaundryOrder, actor: User) -> DeliveryJob:
    if order.collection_job_id:
        job = await db.get(DeliveryJob, order.collection_job_id)
        if job:
            return job
    job = DeliveryJob(
        order_id=order.id,
        leg=JobLeg.COLLECTION.value,
        status=JobStatus.OPEN.value,
        collection_address=order.collection_address,
        dropoff_address=order.laundromat_address,
        collection_latitude=order.collection_latitude,
        collection_longitude=order.collection_longitude,
        dropoff_latitude=order.laundromat_latitude,
        dropoff_longitude=order.laundromat_longitude,
        estimated_earnings=money(settings.driver_collection_fee),
        required_at=order.requested_collection_at,
        bag_count=order.bag_count,
        shoe_pair_count=order.shoe_pair_count,
    )
    estimate_trip(job)
    db.add(job)
    await db.flush()
    order.collection_job_id = job.id
    order.status = LaundryOrderStatus.ACCEPTED.value
    record_history(db, job, JobStatus.OPEN.value, JobStatus.OPEN.value, actor, actor.role.value, "Partner accepted laundry order")
    return job


async def eligible_open_jobs(db: AsyncSession, profile: DriverProfile) -> list[DeliveryJob]:
    if not profile.is_available or profile.verification_status != DriverVerification.VERIFIED.value:
        return []
    skipped = await rejected_job_ids(db, profile.user_id)
    result = await db.execute(select(DeliveryJob).where(DeliveryJob.status == JobStatus.OPEN.value, DeliveryJob.driver_id.is_(None)))
    jobs = []
    for job in result.scalars().all():
        if job.id in skipped:
            continue
        if area_ok(profile, job.collection_address) or area_ok(profile, job.dropoff_address):
            jobs.append(job)
    return jobs


async def accept_job(db: AsyncSession, user: User, job_id: int) -> DeliveryJob:
    profile = await driver_profile(db, user.id)
    if profile.verification_status != DriverVerification.VERIFIED.value:
        raise HTTPException(status_code=403, detail="Driver is not verified")
    if not profile.is_available:
        raise HTTPException(status_code=403, detail="Set yourself available before accepting jobs")
    if not profile.onboarding_complete:
        raise HTTPException(status_code=403, detail="Complete driver onboarding first")
    job = await db.get(DeliveryJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if not (area_ok(profile, job.collection_address) or area_ok(profile, job.dropoff_address)):
        raise HTTPException(status_code=403, detail="Job is outside your service areas")
    next_status = JobStatus.DRIVER_ASSIGNED.value if job.leg == JobLeg.COLLECTION.value else JobStatus.RETURN_DRIVER_ASSIGNED.value
    result = await db.execute(
        update(DeliveryJob)
        .where(DeliveryJob.id == job_id, DeliveryJob.driver_id.is_(None), DeliveryJob.status == JobStatus.OPEN.value)
        .values(driver_id=user.id, status=next_status, assigned_at=datetime.utcnow(), updated_at=datetime.utcnow())
    )
    if result.rowcount != 1:
        raise HTTPException(status_code=409, detail="Job is no longer available")
    await db.refresh(job)
    db.add(JobAssignment(job_id=job.id, driver_id=user.id, action="ACCEPTED", actor_id=user.id))
    record_history(db, job, JobStatus.OPEN.value, next_status, user, "DRIVER", "Driver accepted job")
    order = await db.get(LaundryOrder, job.order_id)
    if job.leg == JobLeg.COLLECTION.value:
        order.collection_driver_id = user.id
        order.status = LaundryOrderStatus.COLLECTING.value
    else:
        order.status = LaundryOrderStatus.RETURNING.value
    db.add(DriverEarning(driver_id=user.id, job_id=job.id, order_id=order.id, amount=job.estimated_earnings, status=EarningStatus.ESTIMATED.value))
    await db.commit()
    await db.refresh(job)
    return job


async def reject_job(db: AsyncSession, user: User, job_id: int, reason: Optional[str]) -> DeliveryJob:
    job = await db.get(DeliveryJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status == JobStatus.OPEN.value and job.driver_id is None:
        db.add(JobAssignment(job_id=job.id, driver_id=user.id, action="REJECTED", reason=reason, actor_id=user.id))
        await db.commit()
        return job
    if job.driver_id != user.id:
        raise HTTPException(status_code=403, detail="You cannot reject this job")
    if job.status not in {JobStatus.DRIVER_ASSIGNED.value, JobStatus.RETURN_DRIVER_ASSIGNED.value}:
        raise HTTPException(status_code=400, detail="This job can no longer be rejected")
    previous = job.status
    job.driver_id = None
    job.status = JobStatus.OPEN.value if job.leg == JobLeg.COLLECTION.value else JobStatus.NEEDS_REASSIGNMENT.value
    job.assigned_at = None
    db.add(JobAssignment(job_id=job.id, driver_id=user.id, action="REJECTED", reason=reason, actor_id=user.id))
    record_history(db, job, previous, job.status, user, "DRIVER", reason or "Driver rejected assignment")
    earning = await db.execute(select(DriverEarning).where(DriverEarning.job_id == job.id))
    row = earning.scalar_one_or_none()
    if row and row.status == EarningStatus.ESTIMATED.value:
        await db.delete(row)
    order = await db.get(LaundryOrder, job.order_id)
    if job.leg == JobLeg.COLLECTION.value:
        order.collection_driver_id = None
        order.status = LaundryOrderStatus.REQUESTED.value
    await db.commit()
    await db.refresh(job)
    return job


async def assign_job(db: AsyncSession, actor: User, job: DeliveryJob, driver_id: int, reason: Optional[str], action: str) -> DeliveryJob:
    driver = await db.get(User, driver_id)
    if not driver or not driver.has_role("DRIVER"):
        raise HTTPException(status_code=400, detail="Driver not found")
    profile = await driver_profile(db, driver_id)
    if profile.verification_status != DriverVerification.VERIFIED.value:
        raise HTTPException(status_code=400, detail="Driver is not verified")
    previous = job.status
    next_status = JobStatus.DRIVER_ASSIGNED.value if job.leg == JobLeg.COLLECTION.value else JobStatus.RETURN_DRIVER_ASSIGNED.value
    job.driver_id = driver_id
    job.status = next_status
    job.assigned_at = datetime.utcnow()
    db.add(JobAssignment(job_id=job.id, driver_id=driver_id, action=action, reason=reason, actor_id=actor.id))
    record_history(db, job, previous, next_status, actor, actor.role.value, reason)
    order = await db.get(LaundryOrder, job.order_id)
    if job.leg == JobLeg.COLLECTION.value:
        order.collection_driver_id = driver_id
        order.status = LaundryOrderStatus.COLLECTING.value
    else:
        order.status = LaundryOrderStatus.RETURNING.value
    existing = await db.execute(select(DriverEarning).where(DriverEarning.job_id == job.id))
    if not existing.scalar_one_or_none():
        db.add(DriverEarning(driver_id=driver_id, job_id=job.id, order_id=order.id, amount=job.estimated_earnings, status=EarningStatus.ESTIMATED.value))
    await db.commit()
    await db.refresh(job)
    return job


async def add_evidence(
    db: AsyncSession, user: User, job: DeliveryJob, kind: str,
    bag_count: Optional[int], shoe_pair_count: Optional[int], notes: Optional[str], photo: Optional[UploadFile],
) -> DeliveryEvidence:
    if job.driver_id != user.id:
        raise HTTPException(status_code=403, detail="You cannot add evidence to this job")
    path = await save_photo(photo)
    if kind in {"COLLECTION", "RETURN_COLLECTION", "CUSTOMER_DELIVERY", "LAUNDROMAT_DROPOFF"} and not path:
        existing = await evidence_for(db, job.id, kind)
        if not existing or not existing.photo_path:
            raise HTTPException(status_code=400, detail="A photo is required for this confirmation")
        path = existing.photo_path
    row = DeliveryEvidence(
        job_id=job.id, order_id=job.order_id, kind=kind, driver_id=user.id,
        bag_count=bag_count, shoe_pair_count=shoe_pair_count, photo_path=path, notes=notes,
    )
    db.add(row)
    if bag_count is not None:
        job.bag_count = bag_count
    if shoe_pair_count is not None:
        job.shoe_pair_count = shoe_pair_count
    await db.commit()
    await db.refresh(row)
    return row


async def advance_job(db: AsyncSession, user: User, job: DeliveryJob, new_status: str, message: Optional[str] = None) -> DeliveryJob:
    if job.driver_id != user.id:
        raise HTTPException(status_code=403, detail="You cannot update another driver's job")
    allowed = COLLECTION_NEXT if job.leg == JobLeg.COLLECTION.value else RETURN_NEXT
    if new_status not in allowed.get(job.status, set()):
        raise HTTPException(status_code=400, detail=f"Cannot move from {job.status} to {new_status}")
    needed = EVIDENCE_REQUIRED.get(new_status)
    if needed:
        evidence = await evidence_for(db, job.id, needed)
        if not evidence or not evidence.photo_path:
            raise HTTPException(status_code=400, detail="Required delivery evidence is missing")
        if needed in {"COLLECTION", "RETURN_COLLECTION"} and evidence.bag_count is None:
            raise HTTPException(status_code=400, detail="Record bag and shoe-pair counts before confirming")
    previous = job.status
    job.status = new_status
    job.updated_at = datetime.utcnow()
    record_history(db, job, previous, new_status, user, "DRIVER", message)
    order = await db.get(LaundryOrder, job.order_id)
    if new_status == JobStatus.LAUNDROMAT_DROPOFF_CONFIRMED.value:
        order.status = LaundryOrderStatus.DROPPED_OFF.value
        job.completed_at = datetime.utcnow()
        await _confirm_earning(db, job, pending=False)
        profile = await driver_profile(db, user.id)
        profile.completed_jobs = (profile.completed_jobs or 0) + 1
    if new_status == JobStatus.COMPLETED.value:
        job.completed_at = datetime.utcnow()
        order.status = LaundryOrderStatus.DELIVERED.value
        await _confirm_earning(db, job, pending=False)
        profile = await driver_profile(db, user.id)
        profile.completed_jobs = (profile.completed_jobs or 0) + 1
    await db.commit()
    await db.refresh(job)
    return job


async def _confirm_earning(db: AsyncSession, job: DeliveryJob, pending: bool) -> None:
    result = await db.execute(select(DriverEarning).where(DriverEarning.job_id == job.id))
    earning = result.scalar_one_or_none()
    if not earning:
        return
    earning.status = EarningStatus.PENDING.value if pending else EarningStatus.CONFIRMED.value
    if not pending:
        earning.confirmed_at = datetime.utcnow()


async def report_issue(db: AsyncSession, user: User, job: DeliveryJob, reason: str) -> DeliveryJob:
    if job.driver_id != user.id:
        raise HTTPException(status_code=403, detail="You cannot report an issue on this job")
    if job.status in {JobStatus.COMPLETED.value, JobStatus.CANCELLED.value}:
        raise HTTPException(status_code=400, detail="This job is already closed")
    previous = job.status
    job.status = JobStatus.ISSUE.value
    job.issue_reason = reason
    record_history(db, job, previous, JobStatus.ISSUE.value, user, "DRIVER", reason)
    order = await db.get(LaundryOrder, job.order_id)
    if job.leg == JobLeg.RETURN.value and previous in {JobStatus.EN_ROUTE_TO_CUSTOMER.value, JobStatus.CUSTOMER_DELIVERY_CONFIRMED.value, JobStatus.ARRIVED_AT_LAUNDROMAT.value, JobStatus.RETURN_COLLECTION_CONFIRMED.value}:
        order.status = LaundryOrderStatus.FAILED_DELIVERY.value
    else:
        order.status = LaundryOrderStatus.ISSUE.value
    db.add(DeliveryEvidence(job_id=job.id, order_id=job.order_id, kind="ISSUE", driver_id=user.id, notes=reason))
    await db.commit()
    await db.refresh(job)
    return job


async def laundromat_advance(db: AsyncSession, user: User, order: LaundryOrder, action: str) -> LaundryOrder:
    shop = await staff_shop(db, user, operate=True)
    if shop.id != order.laundromat_id:
        raise HTTPException(status_code=403, detail="You cannot update this laundry order")
    collection = await db.get(DeliveryJob, order.collection_job_id) if order.collection_job_id else None
    if action == "accept":
        if order.status not in {LaundryOrderStatus.REQUESTED.value, LaundryOrderStatus.AWAITING_QUOTE.value}:
            raise HTTPException(status_code=400, detail="This order cannot be accepted")
        if order.requires_quote and order.quote_status != "APPROVED":
            raise HTTPException(status_code=400, detail="The customer must approve the quote first")
        await open_collection_job(db, order, user)
    elif action == "reject":
        if order.status not in {LaundryOrderStatus.REQUESTED.value, LaundryOrderStatus.AWAITING_QUOTE.value}:
            raise HTTPException(status_code=400, detail="This order cannot be rejected")
        order.status = LaundryOrderStatus.CANCELLED.value
    elif action == "confirm_receipt":
        if not collection or collection.status != JobStatus.LAUNDROMAT_DROPOFF_CONFIRMED.value:
            raise HTTPException(status_code=400, detail="Driver has not confirmed laundromat drop-off")
        if order.status != LaundryOrderStatus.DROPPED_OFF.value:
            raise HTTPException(status_code=400, detail="This order is not waiting for laundromat receipt")
        order.status = LaundryOrderStatus.AT_LAUNDROMAT.value
    elif action == "start_cleaning":
        if order.status != LaundryOrderStatus.AT_LAUNDROMAT.value:
            raise HTTPException(status_code=400, detail="Confirm receipt before cleaning")
        order.status = LaundryOrderStatus.CLEANING.value
    elif action == "complete_cleaning":
        if order.status != LaundryOrderStatus.CLEANING.value:
            raise HTTPException(status_code=400, detail="Cleaning has not started")
        order.status = LaundryOrderStatus.READY_FOR_RETURN.value
        await _open_return(db, order, user)
    else:
        raise HTTPException(status_code=400, detail="Unknown laundromat action")
    await db.commit()
    await db.refresh(order)
    return order


async def _open_return(db: AsyncSession, order: LaundryOrder, actor: User) -> None:
    if order.return_job_id:
        return
    job = DeliveryJob(
        order_id=order.id,
        leg=JobLeg.RETURN.value,
        status=JobStatus.READY_FOR_RETURN.value,
        collection_address=order.laundromat_address,
        dropoff_address=order.collection_address,
        collection_latitude=order.laundromat_latitude,
        collection_longitude=order.laundromat_longitude,
        dropoff_latitude=order.collection_latitude,
        dropoff_longitude=order.collection_longitude,
        estimated_earnings=money(settings.driver_return_fee),
        required_at=datetime.utcnow() + timedelta(hours=4),
        bag_count=order.bag_count,
        shoe_pair_count=order.shoe_pair_count,
    )
    estimate_trip(job)
    db.add(job)
    await db.flush()
    order.return_job_id = job.id
    record_history(db, job, JobStatus.READY_FOR_RETURN.value, JobStatus.READY_FOR_RETURN.value, actor, "BUSINESS", "Ready for return collection")
    original_id = order.collection_driver_id
    if original_id:
        profile = await db.execute(select(DriverProfile).where(DriverProfile.user_id == original_id))
        driver = profile.scalar_one_or_none()
        original = await db.get(User, original_id)
        if driver and original and driver.is_available and driver.verification_status == DriverVerification.VERIFIED.value and original.is_active:
            job.driver_id = original_id
            job.status = JobStatus.RETURN_DRIVER_ASSIGNED.value
            job.assigned_at = datetime.utcnow()
            db.add(JobAssignment(job_id=job.id, driver_id=original_id, action="ASSIGNED", reason="Same driver as collection", actor_id=actor.id))
            record_history(db, job, JobStatus.READY_FOR_RETURN.value, JobStatus.RETURN_DRIVER_ASSIGNED.value, actor, "BUSINESS", "Original collection driver assigned")
            db.add(DriverEarning(driver_id=original_id, job_id=job.id, order_id=order.id, amount=job.estimated_earnings, status=EarningStatus.ESTIMATED.value))
            order.status = LaundryOrderStatus.RETURNING.value
            return
    job.status = JobStatus.NEEDS_REASSIGNMENT.value
    record_history(db, job, JobStatus.READY_FOR_RETURN.value, JobStatus.NEEDS_REASSIGNMENT.value, actor, "BUSINESS", "Original driver unavailable")


async def job_payload(db: AsyncSession, job: DeliveryJob, viewer: User, detail: bool = False) -> dict:
    order = await db.get(LaundryOrder, job.order_id)
    customer = await db.get(User, order.customer_id) if order else None
    assigned = viewer.id == job.driver_id or viewer.has_role("ADMIN")
    payload = {
        "id": job.id,
        "order_id": job.order_id,
        "leg": job.leg,
        "delivery_type": "Customer to laundromat collection" if job.leg == JobLeg.COLLECTION.value else "Laundromat to customer return delivery",
        "status": job.status,
        "collection_location": job.collection_address,
        "dropoff_location": job.dropoff_address,
        "collection_latitude": job.collection_latitude,
        "collection_longitude": job.collection_longitude,
        "dropoff_latitude": job.dropoff_latitude,
        "dropoff_longitude": job.dropoff_longitude,
        "estimated_distance_km": job.estimated_distance_km,
        "estimated_duration_min": job.estimated_duration_min,
        "expected_earnings": job.estimated_earnings,
        "required_at": job.required_at.isoformat() if job.required_at else None,
        "bag_count": job.bag_count if job.bag_count is not None else (order.bag_count if order else None),
        "shoe_pair_count": job.shoe_pair_count if job.shoe_pair_count is not None else (order.shoe_pair_count if order else None),
        "item_notes": order.item_notes if order else None,
        "special_instructions": order.special_instructions if order else None,
        "order_status": order.status if order else None,
        "agreed_price": None,
    }
    if assigned and customer:
        payload["customer_first_name"] = customer.first_name
        payload["customer_phone"] = customer.phone
        payload["issue_reason"] = job.issue_reason
    if detail:
        history = await db.execute(select(JobStatusHistory).where(JobStatusHistory.job_id == job.id).order_by(JobStatusHistory.created_at.asc()))
        evidence = await db.execute(select(DeliveryEvidence).where(DeliveryEvidence.job_id == job.id).order_by(DeliveryEvidence.created_at.asc()))
        payload["history"] = [{
            "previous_status": row.previous_status, "new_status": row.new_status,
            "actor_role": row.actor_role, "message": row.message, "created_at": row.created_at.isoformat(),
        } for row in history.scalars().all()]
        payload["evidence"] = [{
            "id": row.id, "kind": row.kind, "bag_count": row.bag_count, "shoe_pair_count": row.shoe_pair_count,
            "has_photo": bool(row.photo_path), "notes": row.notes, "created_at": row.created_at.isoformat(),
        } for row in evidence.scalars().all()]
        payload["next_statuses"] = sorted((COLLECTION_NEXT if job.leg == JobLeg.COLLECTION.value else RETURN_NEXT).get(job.status, set()))
    return payload
