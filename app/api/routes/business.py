"""Business owner dashboard API"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.config import settings
from app.core.deps import get_current_user, require_roles, require_verified
from app.core.tokens import expiry, new_secret
from app.db.database import get_db
from app.models.booking import BidStatus, Booking, BookingStatus
from app.models.business import Business, BusinessEmployee, EmployeeInvitation
from app.models.payment import Payment
from app.models.user import User
from app.services.catalogue import business_menu, get_catalogue, validate_menu_prices, write_business_menu
from app.services.email import send_email

router = APIRouter(prefix="/api/business", tags=["business"])


class InviteBody(BaseModel):
    first_name: str
    last_name: str
    email: EmailStr
    phone: Optional[str] = None
    role_name: str = "employee"
    permissions: list[str] = ["view_bookings", "update_status"]


class AssignBody(BaseModel):
    employee_user_id: int


class BidBody(BaseModel):
    bid_price: str
    bid_message: Optional[str] = None
    estimated_duration_minutes: Optional[int] = None


async def owned_business(db: AsyncSession, user_id: int) -> Business:
    result = await db.execute(select(Business).where(Business.owner_user_id == user_id))
    business = result.scalar_one_or_none()
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    return business


@router.get("/profile")
async def business_profile(user: User = Depends(require_roles("BUSINESS")), db: AsyncSession = Depends(get_db)):
    business = await owned_business(db, user.id)
    active_statuses = [
        BookingStatus.CUSTOMER_SELECTED, BookingStatus.ON_MY_WAY,
        BookingStatus.AT_LOCATION, BookingStatus.IN_PROGRESS,
    ]
    active = await db.scalar(select(func.count(Booking.id)).where(Booking.business_id == business.id, Booking.status.in_(active_statuses)))
    team = await db.scalar(select(func.count(BusinessEmployee.id)).where(BusinessEmployee.business_id == business.id, BusinessEmployee.is_active == True))
    month_start = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    payments = await db.execute(
        select(Payment).join(Booking, Booking.id == Payment.booking_id).where(
            Booking.business_id == business.id,
            Payment.status == "RELEASED",
            Payment.created_at >= month_start,
        )
    )
    revenue_cents = sum(payment.provider_gross_cents for payment in payments.scalars().all())
    return {"data": {
        "business_name": business.name,
        "description": business.description,
        "location": business.location,
        "logo_url": business.logo_url,
        "kyb_status": business.kyb_status,
        "active_bookings": int(active or 0),
        "team_members": int(team or 0),
        "completed_jobs": business.completed_jobs or 0,
        "average_rating": float(business.average_rating or 0),
        "revenue_this_month": revenue_cents / 100,
        "booking_trend": "Live",
        "team_trend": "Live",
        "instagram": business.instagram,
        "facebook": business.facebook,
        "website": business.website,
    }}


@router.get("/requests")
async def business_requests(user: User = Depends(require_roles("BUSINESS")), db: AsyncSession = Depends(get_db)):
    business = await owned_business(db, user.id)
    categories = business.category_ids or []
    if not categories:
        return []
    result = await db.execute(
        select(Booking).where(
            Booking.category_id.in_(categories),
            Booking.bid_status.in_([BidStatus.OPEN_FOR_BIDS, BidStatus.BIDS_RECEIVED]),
            Booking.provider_id.is_(None),
            Booking.business_id.is_(None),
        ).order_by(Booking.created_at.desc())
    )
    prices = business_menu(business.packages)["prices"]
    rows = []
    for booking in result.scalars().all():
        details = booking.booking_details or {}
        key = details.get("service_key")
        chosen = details.get("provider_user_id")
        if chosen and str(chosen) != str(user.id):
            continue
        if key and key not in prices:
            continue
        rows.append(_public_booking(booking))
    return rows


@router.post("/requests/{booking_id}/accept")
async def accept_menu_request(
    booking_id: int,
    user: User = Depends(require_roles("BUSINESS")),
    db: AsyncSession = Depends(get_db),
):
    """Claim the client's request at the price already on the booking."""
    business = await owned_business(db, user.id)
    booking = await db.get(Booking, booking_id)
    if not booking or booking.provider_id or booking.business_id:
        raise HTTPException(status_code=400, detail="This request is no longer open")
    details = booking.booking_details or {}
    key = details.get("service_key")
    prices = business_menu(business.packages)["prices"]
    if key and key not in prices:
        raise HTTPException(status_code=400, detail="That item is not on your menu")
    chosen = details.get("provider_user_id")
    if chosen and str(chosen) != str(user.id):
        raise HTTPException(status_code=400, detail="This request was sent to someone else")
    booking.business_id = business.id
    booking.status = BookingStatus.ACCEPTED_BY_PROVIDER
    booking.bid_status = BidStatus.PROVIDER_SELECTED
    await db.commit()
    return _public_booking(booking)


@router.get("/bookings")
async def business_bookings(user: User = Depends(require_roles("BUSINESS")), db: AsyncSession = Depends(get_db)):
    business = await owned_business(db, user.id)
    result = await db.execute(select(Booking).where(Booking.business_id == business.id).order_by(Booking.created_at.desc()))
    return [_public_booking(booking) for booking in result.scalars().all()]


@router.post("/employees")
async def invite_employee(
    body: InviteBody,
    user: User = Depends(require_roles("BUSINESS")),
    db: AsyncSession = Depends(get_db),
):
    require_verified(user)
    business = await owned_business(db, user.id)
    raw, hashed = new_secret()
    invitation = EmployeeInvitation(
        business_id=business.id,
        email=str(body.email).lower(),
        first_name=body.first_name,
        last_name=body.last_name,
        phone=body.phone,
        role_name=body.role_name,
        permissions=["view_bookings"] if (body.role_name or "").strip().lower() in {"staff", "employee"} else (body.permissions or ["view_bookings", "update_status"]),
        token_hash=hashed,
        expires_at=expiry(settings.invitation_expire_hours),
        invited_by=user.id,
    )
    db.add(invitation)
    await db.commit()
    await send_email(
        db, invitation.email, "employee_invitation",
        name=body.first_name, business_name=business.name, role_name=body.role_name,
        url=f"{settings.frontend_url}/invite/{raw}",
    )
    return {"id": invitation.id, "email": invitation.email, "expires_at": invitation.expires_at}


@router.get("/employees")
async def list_employees(user: User = Depends(require_roles("BUSINESS")), db: AsyncSession = Depends(get_db)):
    business = await owned_business(db, user.id)
    result = await db.execute(select(BusinessEmployee).where(BusinessEmployee.business_id == business.id))
    employees = []
    for member in result.scalars().all():
        person = await db.get(User, member.user_id)
        employees.append({
            "user_id": member.user_id,
            "name": f"{person.first_name} {person.last_name}" if person else "",
            "email": person.email if person else "",
            "role_name": member.role_name,
            "permissions": member.permissions or [],
            "is_active": member.is_active,
        })
    return employees


@router.post("/bookings/{booking_id}/assign")
async def assign_booking(
    booking_id: int,
    body: AssignBody,
    user: User = Depends(require_roles("BUSINESS")),
    db: AsyncSession = Depends(get_db),
):
    business = await owned_business(db, user.id)
    booking = await db.get(Booking, booking_id)
    if not booking or booking.business_id != business.id:
        raise HTTPException(status_code=404, detail="Booking not found")
    member = await db.execute(
        select(BusinessEmployee).where(
            BusinessEmployee.business_id == business.id,
            BusinessEmployee.user_id == body.employee_user_id,
            BusinessEmployee.is_active == True,
        )
    )
    if not member.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Employee is not on this business")
    booking.assigned_employee_id = body.employee_user_id
    await db.commit()
    return {"booking_id": booking.id, "assigned_employee_id": booking.assigned_employee_id}


class MenuBody(BaseModel):
    prices: dict[str, str] = {}
    assignments: dict[str, list[str]] = {}


async def pricing_actor(db: AsyncSession, user: User, write: bool) -> tuple[Business, bool]:
    if user.has_role("BUSINESS"):
        return await owned_business(db, user.id), True
    result = await db.execute(
        select(BusinessEmployee).where(BusinessEmployee.user_id == user.id, BusinessEmployee.is_active == True)
    )
    member = result.scalar_one_or_none()
    if not member or (write and "manage_pricing" not in (member.permissions or [])):
        raise HTTPException(status_code=403, detail="You cannot change business pricing")
    business = await db.get(Business, member.business_id)
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    return business, False


@router.get("/menu")
async def get_menu(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    business, _owner = await pricing_actor(db, user, write=False)
    return business_menu(business.packages)


@router.put("/menu")
async def put_menu(body: MenuBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    business, is_owner = await pricing_actor(db, user, write=True)
    try:
        prices = validate_menu_prices(await get_catalogue(db), body.prices)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    current = business_menu(business.packages)
    assignments = body.assignments if is_owner else current["assignments"]
    business.packages = write_business_menu(business.packages, prices, assignments)
    await db.commit()
    return business_menu(business.packages)


def _public_booking(booking: Booking) -> dict:
    return {
        "id": booking.id,
        "status": booking.status.value if hasattr(booking.status, "value") else booking.status,
        "bid_status": booking.bid_status.value if booking.bid_status else None,
        "service_id": booking.service_id,
        "category_id": booking.category_id,
        "requested_address": booking.requested_address,
        "requested_date": booking.requested_date,
        "requested_time": booking.requested_time,
        "estimated_price": booking.estimated_price,
        "final_price": booking.final_price,
        "assigned_employee_id": booking.assigned_employee_id,
        "booking_details": booking.booking_details,
    }
