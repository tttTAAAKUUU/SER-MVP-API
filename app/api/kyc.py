"""KYC and screening. Raw identity documents and biometrics are not stored."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.config import settings
from app.core.deps import require_roles, require_verified
from app.db.database import get_db
from app.models.ops import ScreeningRecord
from app.models.provider import ProviderProfile
from app.models.user import User
from app.services.email import send_email

router = APIRouter(prefix="/kyc", tags=["KYC"])


class StartBody(BaseModel):
    consent: bool


class ScreeningBody(BaseModel):
    check_type: str
    consent: bool


@router.post("/start")
async def start_kyc(body: StartBody, user: User = Depends(require_roles("PROVIDER")), db: AsyncSession = Depends(get_db)):
    require_verified(user)
    if not body.consent:
        raise HTTPException(status_code=400, detail="POPIA consent is required")
    result = await db.execute(select(ProviderProfile).where(ProviderProfile.user_id == user.id))
    profile = result.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=404, detail="Provider profile not found")
    profile.kyc_status = "UNDER_REVIEW" if settings.verifynow_api_key else "PENDING"
    record = ScreeningRecord(
        user_id=user.id,
        check_type="identity",
        status=profile.kyc_status,
        consent_at=datetime.utcnow(),
        provider_name="verifynow" if settings.verifynow_api_key else "manual",
        result_summary="Submitted for review. Identity verification is not a criminal-record check.",
    )
    db.add(record)
    await db.commit()
    await send_email(db, user.email, "kyc_submitted", name=user.first_name)
    return {
        "kyc_status": profile.kyc_status,
        "provider": record.provider_name,
        "live": bool(settings.verifynow_api_key),
    }


@router.post("/screening")
async def start_screening(body: ScreeningBody, user: User = Depends(require_roles("PROVIDER")), db: AsyncSession = Depends(get_db)):
    allowed = {"criminal_record", "reference", "qualification", "business_registration"}
    if body.check_type not in allowed:
        raise HTTPException(status_code=400, detail="Unsupported screening type")
    if not body.consent:
        raise HTTPException(status_code=400, detail="POPIA consent is required")
    record = ScreeningRecord(
        user_id=user.id,
        check_type=body.check_type,
        status="PENDING",
        consent_at=datetime.utcnow(),
        result_summary="Awaiting a dedicated screening provider. No documents were stored.",
    )
    db.add(record)
    await db.commit()
    return {"id": record.id, "status": record.status}
