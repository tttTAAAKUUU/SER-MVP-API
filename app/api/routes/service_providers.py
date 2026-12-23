"""Service Provider endpoints - Dashboard API"""
from fastapi import APIRouter, Depends, HTTPException, status, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import Optional
from datetime import datetime

from app.db.database import get_db
from app.models.user import User, UserRole
from app.models.provider import ProviderProfile, ProviderService
from app.models.service import Service, ServiceCategory
from app.models.booking import BidStatus, Booking, BookingStatus
from app.services.catalogue import booking_label, get_catalogue, get_provider_menu
from app.services.eligibility import eligible_requests
from app.models.bid import ProviderBid
from app.models.rating import Rating
from app.schemas.auth import LoginRequest, TokenResponse, UserResponse
from app.core.security import verify_password, create_access_token, create_refresh_token, decode_token
from pydantic import BaseModel

router = APIRouter(prefix="/api/service-providers", tags=["service-providers"])


# ============ SCHEMAS ============
class ProfileUpdate(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    bio: Optional[str] = None
    phone: Optional[str] = None
    service_area: Optional[str] = None


class AppointmentResponse(BaseModel):
    id: int
    service_name: str
    client_name: str
    date_iso: str
    price: float
    location: str
    status: str

    class Config:
        from_attributes = True


class HistoryResponse(BaseModel):
    id: int
    service_name: str
    client_name: str
    rating: float
    price: float
    date: str

    class Config:
        from_attributes = True


# ============ DEPENDENCIES ============
async def get_current_provider(
    db: AsyncSession = Depends(get_db),
    authorization: Optional[str] = Header(None)
) -> User:
    """Extract current provider from Bearer token"""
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

    # Verify user exists and is a provider
    result = await db.execute(select(User).where(User.id == int(token_data.sub)))
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found"
        )

    if user.role != UserRole.PROVIDER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only providers can access this endpoint"
        )

    return user


# ============ ROUTES ============
@router.post("/login", response_model=TokenResponse)
async def provider_login(
    request: LoginRequest,
    db: AsyncSession = Depends(get_db)
):
    """Provider login endpoint"""
    result = await db.execute(select(User).where(User.email == request.email))
    user = result.scalar_one_or_none()

    if not user or not verify_password(request.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )

    if user.role != UserRole.PROVIDER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is not a provider account"
        )

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=UserResponse(
            id=user.id,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            phone=user.phone or "",
            role=user.role.value,
            is_active=user.is_active,
            email_verified=bool(user.email_verified),
            created_at=user.created_at,
        )
    )


@router.get("/profile", response_model=dict)
async def get_provider_profile(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider)
):
    """Get provider's profile"""
    # Get provider profile
    result = await db.execute(
        select(ProviderProfile).where(ProviderProfile.user_id == current_user.id)
    )
    provider_profile = result.scalar_one_or_none()

    # Get provider services. ProviderService.provider_id is the profile id, not the user id.
    services = []
    if provider_profile:
        result = await db.execute(
            select(ProviderService, Service)
            .join(Service, Service.id == ProviderService.service_id)
            .where(
                (ProviderService.provider_id == provider_profile.id) &
                (ProviderService.is_active == True)
            )
        )
        services = result.all()

    # Get ratings
    result = await db.execute(
        select(Rating).where(Rating.provider_id == current_user.id)
    )
    ratings = result.scalars().all()
    avg_rating = (
        sum(r.rating for r in ratings) / len(ratings) if ratings else 0
    )

    return {
        "data": {
            "id": current_user.id,
            "name": f"{current_user.first_name} {current_user.last_name}",
            "email": current_user.email,
            "phone": current_user.phone,
            "email_verified": bool(current_user.email_verified),
            "kyc_status": provider_profile.kyc_status if provider_profile else "NOT_STARTED",
            "verification_status": (
                provider_profile.verification_status.value
                if provider_profile and provider_profile.verification_status
                else "PENDING"
            ),
            "profile": {
                "first_name": current_user.first_name,
                "last_name": current_user.last_name,
                "phone": current_user.phone,
                "bio": provider_profile.bio if provider_profile else None,
                "service_area": provider_profile.service_area if provider_profile else None,
                "rating": float(avg_rating),
                "total_jobs": len(ratings),
            },
            "services": [
                {
                    "id": row.id,
                    "name": service.name if service else "Unknown",
                    "is_active": row.is_active,
                }
                for row, service in services
            ],
        }
    }


@router.put("/profile", response_model=dict)
async def update_provider_profile(
    profile_data: ProfileUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider)
):
    """Update provider profile"""
    # Update user fields
    if profile_data.first_name:
        current_user.first_name = profile_data.first_name
    if profile_data.last_name:
        current_user.last_name = profile_data.last_name
    if profile_data.phone:
        current_user.phone = profile_data.phone

    # Update provider profile
    result = await db.execute(
        select(ProviderProfile).where(ProviderProfile.user_id == current_user.id)
    )
    provider_profile = result.scalar_one_or_none()

    if not provider_profile:
        provider_profile = ProviderProfile(user_id=current_user.id)
        db.add(provider_profile)

    if profile_data.bio:
        provider_profile.bio = profile_data.bio
    if profile_data.service_area:
        provider_profile.service_area = profile_data.service_area

    db.add(current_user)
    db.add(provider_profile)
    await db.commit()

    return {"message": "Profile updated successfully"}


class MenuBody(BaseModel):
    prices: dict[str, str] = {}


class OnboardingBody(BaseModel):
    domains: list[str] = []
    service_area: Optional[str] = None
    bio: Optional[str] = None
    phone: Optional[str] = None


@router.get("/onboarding")
async def get_onboarding(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider),
):
    from app.services.eligibility import is_verified, profile_for_user, service_ids_for_provider
    from app.services.catalogue import get_provider_menu

    profile = await profile_for_user(db, current_user.id)
    services = await service_ids_for_provider(db, current_user.id)
    menu = (await get_provider_menu(db, current_user.id))["prices"]
    return {
        "email_verified": bool(current_user.email_verified),
        "kyc_status": profile.kyc_status if profile else "NOT_STARTED",
        "verified": is_verified(profile),
        "service_area": profile.service_area if profile else None,
        "bio": profile.bio if profile else None,
        "service_count": len(services),
        "menu_count": len(menu),
        "ready_for_jobs": bool(current_user.email_verified and is_verified(profile) and services),
    }


@router.put("/onboarding")
async def save_onboarding(
    body: OnboardingBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider),
):
    from app.services.provider_setup import attach_domain_services, seed_menu_for_domains

    result = await db.execute(select(ProviderProfile).where(ProviderProfile.user_id == current_user.id))
    profile = result.scalar_one_or_none()
    if not profile:
        profile = ProviderProfile(user_id=current_user.id, kyc_status="NOT_STARTED")
        db.add(profile)
    if body.bio is not None:
        profile.bio = body.bio
    if body.service_area is not None:
        profile.service_area = body.service_area
    if body.phone:
        current_user.phone = body.phone
    await db.commit()
    attached = await attach_domain_services(db, current_user.id, body.domains) if body.domains else []
    menu = await seed_menu_for_domains(db, current_user.id, body.domains) if body.domains else {"prices": {}}
    return {
        "service_ids": attached,
        "menu": menu,
        "service_area": profile.service_area,
        "kyc_status": profile.kyc_status,
    }


@router.get("/menu")
async def get_menu(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider),
):
    from app.services.catalogue import get_provider_menu
    return await get_provider_menu(db, current_user.id)


@router.put("/menu")
async def put_menu(
    body: MenuBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider),
):
    from app.services.catalogue import get_catalogue, save_provider_menu, validate_menu_prices
    try:
        prices = validate_menu_prices(await get_catalogue(db), body.prices)
        saved = await save_provider_menu(db, current_user.id, prices)
        from app.services.provider_setup import attach_domain_services
        domains = []
        if any(not str(key).startswith("car:") for key in prices):
            domains.append("cosmetic")
        if any(str(key).startswith("car:") for key in prices):
            domains.append("car")
        if domains:
            await attach_domain_services(db, current_user.id, domains)
        return saved
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/logout", response_model=dict)
async def provider_logout(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider)
):
    """Provider logout endpoint"""
    # Token is invalidated on client side; this is just for logging purposes
    return {"message": "Logged out successfully"}


@router.get("/available-jobs", response_model=list)
async def get_available_jobs(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider)
):
    """Get available job requests for provider"""
    bookings = await eligible_requests(db, current_user.id)
    menu = (await get_provider_menu(db, current_user.id))["prices"]
    catalogue = await get_catalogue(db)
    jobs = []
    for booking in bookings:
        details = booking.booking_details or {}
        key = details.get("service_key")
        if menu and key and key not in menu:
            continue
        service = await db.get(Service, booking.service_id)
        category = await db.get(ServiceCategory, booking.category_id)
        name = (category.name if category else "") .lower()
        if "car" in name:
            category_key = "carwash"
        elif "train" in name or "fit" in name:
            category_key = "fitness"
        elif "clean" in name or "domestic" in name:
            category_key = "domestic"
        else:
            category_key = "grooming"
        jobs.append({
            "id": booking.id,
            "title": booking_label(catalogue, details, service.name if service else "Service request"),
            "menu_item": details.get("service_key") or details.get("clean_type") or details.get("package"),
            "category": category_key,
            "area": booking.requested_address or "",
            "distance": 0,
            "price": float(booking.estimated_price),
            "stars": 0,
            "description": booking.customer_notes or "",
            "booking_details": booking.booking_details,
        })
    return jobs


@router.post("/jobs/{booking_id}/accept")
async def accept_menu_job(
    booking_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider),
):
    """Take the job at the price already calculated from the client's menu choices."""
    booking = await db.get(Booking, booking_id)
    if not booking or booking.provider_id or booking.business_id:
        raise HTTPException(status_code=400, detail="This request is no longer open")
    details = booking.booking_details or {}
    chosen = details.get("provider_user_id")
    if chosen and str(chosen) != str(current_user.id):
        raise HTTPException(status_code=400, detail="This request was sent to someone else")
    key = details.get("service_key")
    menu = (await get_provider_menu(db, current_user.id))["prices"]
    if menu and key and key not in menu:
        raise HTTPException(status_code=400, detail="That item is not on your menu")
    booking.provider_id = current_user.id
    booking.status = BookingStatus.ACCEPTED_BY_PROVIDER
    booking.bid_status = BidStatus.PROVIDER_SELECTED
    await db.commit()
    return {"message": "Accepted at the menu price", "price": booking.estimated_price}


@router.get("/appointments", response_model=list)
async def get_appointments(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider)
):
    """Get provider's active appointments"""
    result = await db.execute(
        select(Booking)
        .where(
            (Booking.provider_id == current_user.id) &
            (Booking.status.in_([
                BookingStatus.ACCEPTED_BY_PROVIDER,
                BookingStatus.CUSTOMER_SELECTED,
                BookingStatus.IN_PROGRESS,
                BookingStatus.ON_MY_WAY,
                BookingStatus.AT_LOCATION,
            ]))
        )
        .order_by(Booking.requested_date)
    )
    bookings = result.scalars().all()
    catalogue = await get_catalogue(db)

    appointments = []
    for b in bookings:
        # Get customer name from User table
        customer_result = await db.execute(
            select(User).where(User.id == b.customer_id)
        )
        customer = customer_result.scalar_one_or_none()
        
        # Get service name
        from app.models.service import Service
        service_result = await db.execute(
            select(Service).where(Service.id == b.service_id)
        )
        service = service_result.scalar_one_or_none()
        
        appointments.append({
            "id": b.id,
            "serviceName": booking_label(catalogue, b.booking_details, service.name if service else "Service request"),
            "category": "grooming",
            "clientName": f"{customer.first_name} {customer.last_name}" if customer else "Unknown",
            "dateISO": b.requested_date.isoformat() if b.requested_date else None,
            "price": float(b.estimated_price),
            "location": b.requested_address or "TBD",
            "status": b.status.value if b.status else "pending",
        })

    return appointments


@router.get("/history", response_model=list)
async def get_job_history(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider)
):
    """Get provider's completed jobs"""
    from app.models.service import Service
    
    result = await db.execute(
        select(Booking).where(
            (Booking.provider_id == current_user.id) &
            (Booking.status == BookingStatus.COMPLETED)
        ).order_by(Booking.updated_at.desc())
    )
    bookings = result.scalars().all()
    catalogue = await get_catalogue(db)

    history = []
    for b in bookings:
        # Get customer name from User table
        customer_result = await db.execute(
            select(User).where(User.id == b.customer_id)
        )
        customer = customer_result.scalar_one_or_none()
        
        # Get service name
        service_result = await db.execute(
            select(Service).where(Service.id == b.service_id)
        )
        service = service_result.scalar_one_or_none()
        
        # Get rating if exists
        rating_result = await db.execute(
            select(Rating).where(
                (Rating.booking_id == b.id) &
                (Rating.provider_id == current_user.id)
            )
        )
        rating = rating_result.scalar_one_or_none()

        history.append({
            "id": b.id,
            "serviceName": booking_label(catalogue, b.booking_details, service.name if service else "Service request"),
            "clientName": f"{customer.first_name} {customer.last_name}" if customer else "Unknown",
            "rating": float(rating.rating) if rating else 0,
            "price": float(b.estimated_price),
            "date": b.updated_at.isoformat() if b.updated_at else None,
        })

    return history


@router.get("/earnings", response_model=dict)
async def get_earnings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_provider)
):
    """Earnings follow settled payouts. Completed jobs are not spendable until release."""
    from app.models.payment import Payment, Payout
    released = await db.execute(
        select(Payout).where(Payout.provider_user_id == current_user.id, Payout.status == "SETTLED")
    )
    payouts = released.scalars().all()
    held = await db.execute(
        select(Payment).join(Booking, Booking.id == Payment.booking_id).where(
            Booking.provider_id == current_user.id,
            Payment.status.in_(["HELD_IN_ESCROW", "RELEASE_REQUESTED", "PAID"]),
        )
    )
    held_rows = held.scalars().all()
    available = sum(row.amount_cents for row in payouts) / 100
    pending = sum(row.provider_gross_cents for row in held_rows) / 100
    return {
        "available_payout": available,
        "pending_escrow": pending,
        "total_earnings": available,
        "total_jobs": len(payouts),
        "average_job_value": available / len(payouts) if payouts else 0,
        "currency": "ZAR",
    }
