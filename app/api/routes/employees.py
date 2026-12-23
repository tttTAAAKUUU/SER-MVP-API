"""Employee invitation acceptance and employee dashboard"""
from __future__ import annotations

from datetime import datetime

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.api.routes.auth import _tokens
from app.core.deps import require_roles
from app.core.security import hash_password, verify_password
from app.core.tokens import hash_secret
from app.db.database import get_db
from app.models.booking import Booking
from app.models.business import Business, BusinessEmployee, EmployeeInvitation
from app.models.driver import LaundryOrder
from app.models.user import User, UserRole
from app.services.email import send_email

router = APIRouter(prefix="/api/employees", tags=["employees"])


class AcceptBody(BaseModel):
    token: str
    password: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None


@router.get("/invitations/{token}")
async def preview_invitation(token: str, db: AsyncSession = Depends(get_db)):
    invitation = await _invitation(db, token)
    business = await db.get(Business, invitation.business_id)
    return {
        "email": invitation.email,
        "first_name": invitation.first_name,
        "last_name": invitation.last_name,
        "business_name": business.name if business else "",
        "role_name": invitation.role_name,
    }


@router.post("/invitations/accept")
async def accept_invitation(body: AcceptBody, db: AsyncSession = Depends(get_db)):
    invitation = await _invitation(db, body.token)
    if len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    result = await db.execute(select(User).where(User.email == invitation.email))
    user = result.scalar_one_or_none()
    if user:
        if not verify_password(body.password, user.password_hash):
            raise HTTPException(status_code=401, detail="Existing account password does not match")
        if user.role != UserRole.EMPLOYEE:
            extra = list(user.extra_roles or [])
            if "EMPLOYEE" not in extra:
                extra.append("EMPLOYEE")
            user.extra_roles = extra
    else:
        user = User(
            email=invitation.email,
            phone=invitation.phone or "",
            first_name=body.first_name or invitation.first_name,
            last_name=body.last_name or invitation.last_name,
            password_hash=hash_password(body.password),
            role=UserRole.EMPLOYEE,
            email_verified=True,
        )
        db.add(user)
        await db.flush()
    existing = await db.execute(select(BusinessEmployee).where(BusinessEmployee.user_id == user.id))
    member = existing.scalar_one_or_none()
    if member and member.business_id != invitation.business_id:
        raise HTTPException(status_code=409, detail="This account is already linked to another business")
    if not member:
        db.add(BusinessEmployee(
            business_id=invitation.business_id,
            user_id=user.id,
            role_name=invitation.role_name,
            permissions=invitation.permissions or ["view_bookings", "update_status"],
        ))
    invitation.used_at = datetime.utcnow()
    await db.commit()
    await db.refresh(user)
    business = await db.get(Business, invitation.business_id)
    await send_email(db, user.email, "employee_activated", name=user.first_name, business_name=business.name if business else "")
    return _tokens(user)


@router.get("/me")
async def employee_home(user: User = Depends(require_roles("EMPLOYEE")), db: AsyncSession = Depends(get_db)):
    member = await _member(db, user.id)
    business = await db.get(Business, member.business_id)
    bookings = await _assigned(db, user.id)
    completed = [booking for booking in bookings if str(getattr(booking.status, "value", booking.status)) == "COMPLETED"]
    return {
        "business_name": business.name if business else "",
        "logo_url": business.logo_url if business else None,
        "permissions": member.permissions or [],
        "assigned_bookings": [_brief(booking) for booking in bookings],
        "upcoming": [_brief(booking) for booking in bookings if str(getattr(booking.status, "value", booking.status)) != "COMPLETED"],
        "completed_jobs": len(completed),
        "laundry_orders": [
            {"id": row.id, "status": row.status, "bag_count": row.bag_count, "shoe_pair_count": row.shoe_pair_count, "collection_address": row.collection_address}
            for row in (await db.execute(select(LaundryOrder).where(LaundryOrder.laundromat_id == member.business_id).order_by(LaundryOrder.created_at.desc()).limit(50))).scalars().all()
        ] if business and business.is_laundry_partner else [],
    }


@router.get("/bookings")
async def employee_bookings(user: User = Depends(require_roles("EMPLOYEE")), db: AsyncSession = Depends(get_db)):
    return [_brief(booking) for booking in await _assigned(db, user.id)]


async def _invitation(db: AsyncSession, raw: str) -> EmployeeInvitation:
    result = await db.execute(select(EmployeeInvitation).where(EmployeeInvitation.token_hash == hash_secret(raw)))
    invitation = result.scalar_one_or_none()
    if not invitation or invitation.used_at or invitation.expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="Invitation is invalid or expired")
    return invitation


async def _member(db: AsyncSession, user_id: int) -> BusinessEmployee:
    result = await db.execute(select(BusinessEmployee).where(BusinessEmployee.user_id == user_id, BusinessEmployee.is_active == True))
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=403, detail="Employee profile not found")
    return member


async def _assigned(db: AsyncSession, user_id: int) -> list:
    result = await db.execute(select(Booking).where(Booking.assigned_employee_id == user_id).order_by(Booking.requested_date))
    return result.scalars().all()


def _brief(booking: Booking) -> dict:
    return {
        "id": booking.id,
        "status": booking.status.value if hasattr(booking.status, "value") else booking.status,
        "requested_address": booking.requested_address,
        "requested_date": booking.requested_date,
        "requested_time": booking.requested_time,
        "service_id": booking.service_id,
        "customer_id": booking.customer_id,
    }
