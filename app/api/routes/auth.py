"""Authentication endpoints"""
from fastapi import APIRouter, Depends, HTTPException, status, Header, Request
from datetime import datetime, timedelta
import time
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import Optional

from app.db.database import get_db
from app.models.user import User, UserRole
from app.models.customer import CustomerProfile
from app.models.provider import ProviderProfile
from app.models.business import Business, EmployeeInvitation
from app.models.driver import DriverProfile
from app.models.ops import AuthToken
from pydantic import BaseModel
from app.schemas.auth import (
    CustomerSignupRequest, ProviderSignupRequest, LoginRequest, TokenResponse, UserResponse, RegisterRequest
)
from app.core.security import (
    hash_password, verify_password, create_access_token, create_refresh_token, decode_token
)
from app.core.config import settings
from app.core.tokens import new_secret, expiry
from app.services.email import public_app_url, send_email
from app.services.referrals import attribute_signup

router = APIRouter(prefix="/auth", tags=["auth"])

_buckets: dict = {}


def _limit(request: Request, bucket: str, limit: int = 10) -> None:
    ip = request.client.host if request.client else "local"
    now = time.time()
    key = f"{bucket}:{ip}"
    hits = [stamp for stamp in _buckets.get(key, []) if now - stamp < 60]
    if len(hits) >= limit:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many requests")
    hits.append(now)
    _buckets[key] = hits


def _tokens(user: User, email_status: Optional[str] = None, verify_url: Optional[str] = None) -> TokenResponse:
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
        ),
        email_status=email_status,
        verify_url=verify_url,
    )


async def _issue_verification(db, user: User) -> None:
    raw, hashed = new_secret()
    db.add(AuthToken(user_id=user.id, purpose="verify", token_hash=hashed, expires_at=expiry(24)))
    await db.commit()
    await send_email(
        db,
        user.email,
        "email_verification",
        name=user.first_name,
        url=f"{public_app_url(user.role.value)}/verify-email?token={raw}",
    )


@router.post("/customer/signup", response_model=TokenResponse)
async def customer_signup(request: CustomerSignupRequest, db: AsyncSession = Depends(get_db)):
    """Customer signup"""
    # Check if user exists
    result = await db.execute(select(User).where(User.email == request.email))
    existing_user = result.scalar_one_or_none()
    
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered"
        )
    
    # Create user
    user = User(
        email=request.email,
        phone=request.phone,
        first_name=request.first_name,
        last_name=request.last_name,
        password_hash=hash_password(request.password),
        role=UserRole.CUSTOMER,
    )
    
    db.add(user)
    await db.commit()
    await db.refresh(user)
    
    # Generate tokens
    access_token = create_access_token({
        "sub": str(user.id),
        "role": UserRole.CUSTOMER.value
    })
    refresh_token = create_refresh_token({
        "sub": str(user.id),
        "role": UserRole.CUSTOMER.value
    })
    
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=UserResponse(
            id=user.id,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            phone=user.phone,
            role=UserRole.CUSTOMER.value,
            is_active=user.is_active,
            created_at=user.created_at,
        )
    )


@router.post("/provider/signup", response_model=TokenResponse)
async def provider_signup(request: ProviderSignupRequest, db: AsyncSession = Depends(get_db)):
    """Provider signup"""
    # Check if user exists
    result = await db.execute(select(User).where(User.email == request.email))
    existing_user = result.scalar_one_or_none()
    
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered"
        )
    
    # Create user
    user = User(
        email=request.email,
        phone=request.phone,
        first_name=request.first_name,
        last_name=request.last_name,
        password_hash=hash_password(request.password),
        role=UserRole.PROVIDER,
    )
    
    db.add(user)
    await db.commit()
    await db.refresh(user)
    
    # Generate tokens
    access_token = create_access_token({
        "sub": str(user.id),
        "role": UserRole.PROVIDER.value
    })
    refresh_token = create_refresh_token({
        "sub": str(user.id),
        "role": UserRole.PROVIDER.value
    })
    
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=UserResponse(
            id=user.id,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            phone=user.phone,
            role=UserRole.PROVIDER.value,
            is_active=user.is_active,
            created_at=user.created_at,
        )
    )


@router.post("/login", response_model=TokenResponse)
async def login(request: LoginRequest, db: AsyncSession = Depends(get_db)):
    """Login endpoint"""
    result = await db.execute(select(User).where(User.email == request.email))
    user = result.scalar_one_or_none()
    
    if not user or not verify_password(request.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )
    if user.is_suspended or not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is not active")
    
    if request.role and not user.has_role(request.role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"User role mismatch. User is {user.role.value}, not {request.role}"
        )
    return _tokens(user)


@router.post("/register", response_model=TokenResponse)
async def register(
    payload: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """Unified registration endpoint for customers, providers, and businesses"""
    _limit(request, "register")
    if payload.password_confirm and payload.password != payload.password_confirm:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Passwords do not match")

    email = str(payload.email or payload.owner_email or "").lower().strip()
    if not email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email is required")

    result = await db.execute(select(User).where(User.email == email))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")

    role_upper = payload.role.upper() if payload.role else "CUSTOMER"
    if role_upper == "CUSTOMER":
        user_role = UserRole.CUSTOMER
        first_name = payload.first_name or "User"
        last_name = payload.last_name or ""
        phone = payload.phone or ""
    elif role_upper == "PROVIDER":
        user_role = UserRole.PROVIDER
        first_name = payload.first_name or "Provider"
        last_name = payload.last_name or ""
        phone = payload.phone or ""
    elif role_upper == "BUSINESS":
        user_role = UserRole.BUSINESS
        first_name = payload.owner_first_name or payload.first_name or "Business"
        last_name = payload.owner_last_name or payload.last_name or ""
        phone = payload.owner_phone or payload.phone or ""
    elif role_upper == "DRIVER":
        user_role = UserRole.DRIVER
        first_name = payload.first_name or "Driver"
        last_name = payload.last_name or ""
        phone = payload.phone or ""
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid role. Must be CUSTOMER, PROVIDER, BUSINESS, or DRIVER")

    user = User(
        email=email,
        phone=phone,
        first_name=first_name,
        last_name=last_name,
        password_hash=hash_password(payload.password),
        role=user_role,
        email_verified=False,
    )
    db.add(user)
    await db.flush()

    if user_role == UserRole.CUSTOMER:
        db.add(CustomerProfile(user_id=user.id))
    elif user_role == UserRole.PROVIDER:
        db.add(ProviderProfile(user_id=user.id, kyc_status="NOT_STARTED", bio=payload.bio))
    elif user_role == UserRole.DRIVER:
        db.add(DriverProfile(user_id=user.id, verification_status="PENDING", service_areas=[]))
    else:
        business = Business(
            owner_user_id=user.id,
            name=payload.business_name or f"{first_name} {last_name}".strip(),
            description=payload.business_description,
            phone=payload.business_phone or phone,
            location=payload.business_location,
            instagram=payload.instagram,
            facebook=payload.facebook,
            twitter=payload.twitter,
            website=payload.website,
            kyb_status="NOT_STARTED",
        )
        db.add(business)
        await db.flush()
        for employee in payload.employees or []:
            raw, hashed = new_secret()
            db.add(EmployeeInvitation(
                business_id=business.id,
                email=str(employee.email).lower(),
                first_name=employee.first_name,
                last_name=employee.last_name,
                phone=employee.phone,
                role_name=employee.role or "employee",
                permissions=["view_bookings", "update_status"],
                token_hash=hashed,
                expires_at=expiry(settings.invitation_expire_hours),
                invited_by=user.id,
            ))
            await send_email(
                None,
                str(employee.email),
                "employee_invitation",
                name=employee.first_name,
                business_name=business.name,
                role_name=employee.role or "employee",
                url=f"{public_app_url('BUSINESS')}/invite/{raw}",
            )

    await attribute_signup(db, user, payload.referral_code)
    raw, hashed = new_secret()
    db.add(AuthToken(user_id=user.id, purpose="verify", token_hash=hashed, expires_at=expiry(24)))
    await db.commit()
    await db.refresh(user)
    verify_url = f"{public_app_url(user.role.value)}/verify-email?token={raw}"
    email_status = await send_email(
        db,
        user.email,
        "email_verification",
        name=user.first_name,
        url=verify_url,
    )
    if user_role == UserRole.PROVIDER:
        await send_email(db, user.email, "provider_registration", name=user.first_name)
    elif user_role == UserRole.BUSINESS:
        await send_email(db, user.email, "business_registration", name=user.first_name, business_name=payload.business_name or "")
    elif user_role == UserRole.DRIVER:
        await send_email(db, user.email, "driver_registration", name=user.first_name)
    local_link = verify_url if settings.debug and email_status != "sent" else None
    return _tokens(user, email_status=email_status, verify_url=local_link)


class RefreshBody(BaseModel):
    refresh_token: str


@router.post("/refresh", response_model=TokenResponse)
async def refresh(body: RefreshBody, db: AsyncSession = Depends(get_db)):
    token_data = decode_token(body.refresh_token)
    if not token_data:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    user = await db.get(User, int(token_data.sub))
    if not user or user.is_suspended or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    return _tokens(user)


@router.get("/me", response_model=UserResponse)
async def get_current_user(
    authorization: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db)
):
    """Get current user from token"""
    try:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not authenticated"
            )
        
        token = authorization.split(" ")[1]
        token_data = decode_token(token)
        
        if not token_data:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token"
            )
        
        user_id = int(token_data.sub)
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        if user.is_suspended or not user.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is not active")
        return _tokens(user).user
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Error fetching user")
