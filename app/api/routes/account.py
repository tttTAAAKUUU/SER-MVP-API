"""Email verification, password reset, Google sign-in and account lifecycle"""
import asyncio
from datetime import datetime

import httpx
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.api.routes.auth import _limit, _tokens
from app.schemas.auth import TokenResponse
from app.core.config import settings
from app.core.deps import get_current_user
from app.core.security import hash_password
from app.core.tokens import expiry, hash_secret, new_secret
from app.db.database import get_db
from app.models.customer import CustomerProfile
from app.models.ops import AuthToken
from app.models.provider import ProviderProfile
from app.models.user import User, UserRole
from app.services.email import public_app_url, send_email
from app.services.referrals import attribute_signup

router = APIRouter(prefix="/auth", tags=["auth"])


class TokenBody(BaseModel):
    token: str


class ResetBody(BaseModel):
    token: str
    password: str


class EmailBody(BaseModel):
    email: EmailStr


class GoogleBody(BaseModel):
    credential: str
    role: str = "CUSTOMER"
    referral_code: Optional[str] = None


class RoleBody(BaseModel):
    role: str


@router.post("/verify-email", response_model=TokenResponse)
async def verify_email(body: TokenBody, db: AsyncSession = Depends(get_db)):
    token = await _consume_token(db, body.token, "verify")
    user = await db.get(User, token.user_id)
    if not user:
        raise HTTPException(status_code=400, detail="Invalid token")
    user.email_verified = True
    await db.commit()
    try:
        await asyncio.wait_for(
            send_email(db, user.email, "welcome", name=user.first_name),
            timeout=8,
        )
    except Exception:
        pass
    return _tokens(user)


@router.post("/forgot-password")
async def forgot_password(body: EmailBody, request: Request, db: AsyncSession = Depends(get_db)):
    _limit(request, "forgot", 5)
    result = await db.execute(select(User).where(User.email == str(body.email).lower()))
    user = result.scalar_one_or_none()
    if user and user.password_hash:
        raw, hashed = new_secret()
        db.add(AuthToken(user_id=user.id, purpose="reset", token_hash=hashed, expires_at=expiry(1)))
        await db.commit()
        await send_email(db, user.email, "password_reset", name=user.first_name, url=f"{public_app_url(user.role.value)}/reset-password?token={raw}")
    return {"ok": True}


@router.post("/resend-verification")
async def resend_verification(body: EmailBody, request: Request, db: AsyncSession = Depends(get_db)):
    _limit(request, "resend", 5)
    result = await db.execute(select(User).where(User.email == str(body.email).lower()))
    user = result.scalar_one_or_none()
    if user and not user.email_verified:
        raw, hashed = new_secret()
        db.add(AuthToken(user_id=user.id, purpose="verify", token_hash=hashed, expires_at=expiry(24)))
        await db.commit()
        verify_url = f"{public_app_url(user.role.value)}/verify-email?token={raw}"
        email_status = await send_email(
            db,
            user.email,
            "email_verification",
            name=user.first_name,
            url=verify_url,
        )
        payload = {"ok": True, "email_status": email_status}
        if settings.debug and email_status != "sent":
            payload["verify_url"] = verify_url
        return payload
    return {"ok": True}


@router.post("/reset-password")
async def reset_password(body: ResetBody, db: AsyncSession = Depends(get_db)):
    if len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    token = await _consume_token(db, body.token, "reset")
    user = await db.get(User, token.user_id)
    if not user:
        raise HTTPException(status_code=400, detail="Invalid token")
    user.password_hash = hash_password(body.password)
    await db.commit()
    return {"ok": True}


@router.post("/google")
async def google_sign_in(body: GoogleBody, db: AsyncSession = Depends(get_db)):
    if not settings.google_client_id:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured")
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": body.credential})
    if response.status_code != 200:
        raise HTTPException(status_code=401, detail="Google sign-in failed")
    info = response.json()
    if info.get("aud") != settings.google_client_id:
        raise HTTPException(status_code=401, detail="Google sign-in failed")
    if info.get("email_verified") not in (True, "true"):
        raise HTTPException(status_code=403, detail="Google email is not verified")
    email = str(info.get("email", "")).lower()
    result = await db.execute(select(User).where((User.email == email) | (User.google_sub == info.get("sub"))))
    user = result.scalar_one_or_none()
    if user:
        user.google_sub = info.get("sub")
        user.email_verified = True
        if user.is_suspended or not user.is_active:
            raise HTTPException(status_code=403, detail="Account is not active")
    else:
        role_name = body.role.upper()
        if role_name not in ("CUSTOMER", "PROVIDER"):
            role_name = "CUSTOMER"
        user = User(
            email=email,
            phone="",
            first_name=info.get("given_name") or "Google",
            last_name=info.get("family_name") or "User",
            password_hash=hash_password(new_secret()[0]),
            role=UserRole[role_name],
            email_verified=True,
            google_sub=info.get("sub"),
        )
        db.add(user)
        await db.flush()
        if user.role == UserRole.PROVIDER:
            db.add(ProviderProfile(user_id=user.id, kyc_status="NOT_STARTED"))
        else:
            db.add(CustomerProfile(user_id=user.id))
        await attribute_signup(db, user, body.referral_code)
    await db.commit()
    await db.refresh(user)
    return _tokens(user)


@router.post("/roles")
async def add_role(body: RoleBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    role_name = body.role.upper()
    if role_name not in ("CUSTOMER", "PROVIDER"):
        raise HTTPException(status_code=400, detail="You can add a customer or provider role")
    if user.has_role(role_name):
        return {"role": user.role.value, "extra_roles": user.extra_roles or []}
    extra = list(user.extra_roles or [])
    extra.append(role_name)
    user.extra_roles = extra
    if role_name == "PROVIDER":
        existing = await db.execute(select(ProviderProfile).where(ProviderProfile.user_id == user.id))
        if not existing.scalar_one_or_none():
            db.add(ProviderProfile(user_id=user.id, kyc_status="NOT_STARTED"))
    if role_name == "CUSTOMER":
        existing = await db.execute(select(CustomerProfile).where(CustomerProfile.user_id == user.id))
        if not existing.scalar_one_or_none():
            db.add(CustomerProfile(user_id=user.id))
    await db.commit()
    return {"role": user.role.value, "extra_roles": user.extra_roles}


@router.post("/account/deletion-request")
async def request_deletion(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    user.deletion_requested_at = datetime.utcnow()
    await db.commit()
    return {"requested": True}


@router.post("/logout")
async def logout():
    return {"ok": True}


async def _consume_token(db: AsyncSession, raw: str, purpose: str) -> AuthToken:
    result = await db.execute(select(AuthToken).where(AuthToken.token_hash == hash_secret(raw), AuthToken.purpose == purpose))
    token = result.scalar_one_or_none()
    if not token or token.used_at or token.expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="Invalid or expired token")
    token.used_at = datetime.utcnow()
    return token
