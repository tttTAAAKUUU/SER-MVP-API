"""Booking endpoints"""
from fastapi import APIRouter, Depends, HTTPException, status, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from datetime import datetime
from typing import Optional

from app.db.database import get_db
from app.models.booking import Booking, BookingStatus, BidStatus, BookingStatusUpdate
from app.models.service import Service, ServiceCategory
from app.models.user import User
from app.models.referral import ReferralAttribution
from app.schemas.booking import (
    BookingCreateRequest, BookingResponse, BookingListResponse,
    BookingStatusUpdateRequest, BookingStatusUpdateResponse
)
from app.services.catalogue import get_catalogue, price_override, strip_client_prices
from app.services.pricing_engine import pricing_engine
from app.services.request_matching import request_matcher
from app.services.notification_service import notification_service
from app.services.referrals import reserve_discount
from app.services.payments import payment_service
from app.core.security import decode_token
from app.core.config import settings
from app.core.deps import require_verified

router = APIRouter(prefix="/bookings", tags=["bookings"])


async def get_current_customer(
    db: AsyncSession = Depends(get_db),
    authorization: Optional[str] = Header(None)
) -> User:
    """Extract current customer from Bearer token"""
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authorization header"
        )

    try:
        scheme, token = authorization.split()
        if scheme.lower() != "bearer":
            raise ValueError("Invalid auth scheme")
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authorization header format"
        )

    token_data = decode_token(token)
    if not token_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token"
        )

    # Get user from database
    result = await db.execute(select(User).where(User.id == int(token_data.sub)))
    user = result.scalar_one_or_none()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found"
        )
    
    return user


@router.post("/", response_model=BookingResponse)
async def create_booking(
    request: BookingCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_customer)
):
    """Create a new booking request"""
    if not current_user.has_role("CUSTOMER"):
        raise HTTPException(status_code=403, detail="Only customers can create requests")
    require_verified(current_user)
    customer_id = current_user.id
    
    # Get service for pricing type
    result = await db.execute(select(Service).where(Service.id == request.service_id))
    service = result.scalar_one_or_none()
    
    if not service:
        raise HTTPException(status_code=404, detail="Service not found")
    
    # Get category name for context
    result = await db.execute(
        select(ServiceCategory).where(ServiceCategory.id == request.category_id)
    )
    category = result.scalar_one_or_none()
    category_name = category.name if category else None
    
    # Prices on the request are ignored. The catalogue and, for a chosen provider, their saved menu set the figure.
    details = dict(request.booking_details or {})
    training = bool(category and "train" in (category.name or "").lower())
    if not training:
        details = strip_client_prices(details)
    config = await get_catalogue(db)
    kind = "domestic"
    lowered = (category_name or "").lower()
    if "car" in lowered:
        kind = "car_wash"
    elif any(word in lowered for word in ("cosmetic", "beauty", "groom")):
        kind = "cosmetics"
    elif training:
        kind = "other"
    provider_price, provider_type = await price_override(db, details.get("provider_user_id"), details, kind)
    try:
        pricing_result = pricing_engine.calculate_price(
            pricing_type=service.pricing_type.value if hasattr(service.pricing_type, "value") else service.pricing_type,
            booking_details=details,
            provider_price=provider_price,
            category_name=category_name,
            catalogue=config,
            provider_type=provider_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    details["price_snapshot"] = {
        "version": config.get("version", 1),
        "currency": "ZAR",
        "service_value": str(pricing_result.base_price),
        "travel_fee": str(pricing_result.travel_fee),
        "booking_fee": str(pricing_result.booking_fee),
        "customer_total": str(pricing_result.customer_total),
        "commission_percent": str(pricing_result.commission_percent),
        "commission_amount": str(pricing_result.commission_amount),
        "provider_gross": str(pricing_result.provider_gross),
        "requires_quote": pricing_result.requires_quote,
        "breakdown": pricing_result.breakdown,
        "approval_rule": "The customer must approve any material change to this scope or price before extra work.",
    }

    discount, code, attribution = await reserve_discount(db, customer_id, pricing_result.base_price)
    job_price = pricing_result.base_price + pricing_result.travel_fee
    booking = Booking(
        customer_id=customer_id,
        service_id=request.service_id,
        category_id=request.category_id,
        booking_details=details,
        requested_latitude=request.requested_latitude,
        requested_longitude=request.requested_longitude,
        requested_address=request.requested_address,
        requested_date=request.requested_date.replace(tzinfo=None) if request.requested_date.tzinfo else request.requested_date,
        requested_time=request.requested_time,
        estimated_price=str(job_price),
        commission_amount=str(pricing_result.commission_amount),
        provider_gross=str(pricing_result.provider_gross),
        commission_percent=str(pricing_result.commission_percent),
        booking_fee=str(pricing_result.booking_fee),
        discount_amount=str(discount),
        referral_code=code,
        status=BookingStatus.REQUESTED,
        bid_status=BidStatus.OPEN_FOR_BIDS,
        customer_notes=request.customer_notes,
    )
    
    db.add(booking)
    await db.flush()
    if attribution:
        attribution.reserved_booking_id = booking.id
    await db.commit()
    await db.refresh(booking)
    
    # Distribute to matching providers (NEW)
    matching_providers = await request_matcher.find_matching_providers(booking, db)
    
    if matching_providers:
        provider_ids = [p["provider_id"] for p in matching_providers]
        await notification_service.notify_providers_of_new_job(
            db=db,
            booking_id=booking.id,
            provider_ids=provider_ids,
            service_name=service.name if service else "Service",
            location=booking.requested_address or "Specified location",
            estimated_price=booking.estimated_price,
        )
    
    return booking


@router.get("/", response_model=list[BookingListResponse])
async def list_customer_bookings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_customer)
):
    """List customer's bookings"""
    if not current_user.has_role("CUSTOMER"):
        raise HTTPException(status_code=403, detail="Only customers can list these bookings")
    # Get bookings for the authenticated customer
    result = await db.execute(
        select(Booking).where(Booking.customer_id == current_user.id).order_by(Booking.created_at.desc())
    )
    bookings = result.scalars().all()
    return bookings


@router.get("/{booking_id}", response_model=BookingResponse)
async def get_booking(
    booking_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_customer),
):
    """Get booking details for a participant only"""
    result = await db.execute(select(Booking).where(Booking.id == booking_id))
    booking = result.scalar_one_or_none()
    if not booking or not _participant(current_user, booking):
        raise HTTPException(status_code=404, detail="Booking not found")
    return booking


def _participant(user: User, booking: Booking) -> bool:
    if user.has_role("ADMIN"):
        return True
    return user.id in (booking.customer_id, booking.provider_id, booking.assigned_employee_id)


PROVIDER_TRANSITIONS = {
    "ACCEPTED_BY_PROVIDER": {"ON_MY_WAY", "CANCELLED"},
    "CUSTOMER_SELECTED": {"ON_MY_WAY", "CANCELLED"},
    "ON_MY_WAY": {"AT_LOCATION", "CANCELLED"},
    "AT_LOCATION": {"IN_PROGRESS", "CANCELLED"},
    "IN_PROGRESS": {"CANCELLED"},
}
CUSTOMER_TRANSITIONS = {
    "REQUESTED": {"CANCELLED"},
    "CUSTOMER_SELECTED": {"CANCELLED"},
    "ON_MY_WAY": {"CANCELLED"},
    "IN_PROGRESS": {"COMPLETED", "DISPUTED"},
}


@router.patch("/{booking_id}/status", response_model=BookingStatusUpdateResponse)
async def update_booking_status(
    booking_id: int,
    request: BookingStatusUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_customer),
):
    """Update booking status. The caller cannot choose a role the account does not have."""
    result = await db.execute(select(Booking).where(Booking.id == booking_id))
    booking = result.scalar_one_or_none()
    if not booking or not _participant(current_user, booking):
        raise HTTPException(status_code=404, detail="Booking not found")

    acting = None
    if current_user.id == booking.customer_id and current_user.has_role("CUSTOMER"):
        acting = "CUSTOMER"
    elif current_user.id in (booking.provider_id, booking.assigned_employee_id):
        acting = "PROVIDER"
    if not acting:
        raise HTTPException(status_code=403, detail="You cannot update this booking")

    current = booking.status.value if hasattr(booking.status, "value") else str(booking.status)
    allowed = CUSTOMER_TRANSITIONS if acting == "CUSTOMER" else PROVIDER_TRANSITIONS
    if request.new_status not in allowed.get(current, set()):
        raise HTTPException(status_code=400, detail=f"Cannot change status from {current} to {request.new_status}")

    previous = booking.status
    booking.status = BookingStatus[request.new_status]
    status_update = BookingStatusUpdate(
        booking_id=booking_id,
        previous_status=previous,
        new_status=booking.status,
        triggered_by_role=acting,
        triggered_by_user_id=current_user.id,
        message=request.message,
    )
    db.add(status_update)
    if request.new_status == "CANCELLED" and booking.referral_code:
        attribution = await db.execute(select(ReferralAttribution).where(ReferralAttribution.reserved_booking_id == booking.id))
        row = attribution.scalar_one_or_none()
        if row and not row.consumed_booking_id:
            row.reserved_booking_id = None
    await db.commit()
    await db.refresh(status_update)

    if request.new_status == "COMPLETED":
        await payment_service.mark_release_requested(db, booking.id)
        from app.models.payment import Payment
        payment_row = await db.execute(select(Payment).where(Payment.booking_id == booking.id))
        payment = payment_row.scalar_one_or_none()
        if payment and payment.status == "RELEASE_REQUESTED":
            try:
                await payment_service.release(db, payment)
            except HTTPException:
                pass
        await notification_service.create_notification(
            db=db, user_id=booking.customer_id, notification_type="REVIEW_REQUEST",
            title="How was the service?", message="Your booking is complete. You can leave a review.",
            booking_id=booking.id,
        )

    other_id = booking.provider_id if acting == "CUSTOMER" else booking.customer_id
    if other_id:
        await notification_service.create_notification(
            db=db, user_id=other_id, notification_type="STATUS_UPDATE",
            title=f"Booking {request.new_status.replace('_', ' ').lower()}",
            message=request.message or f"Status is now {request.new_status}",
            booking_id=booking.id,
        )
    return status_update
