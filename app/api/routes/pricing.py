"""Catalogue and server-side price estimates.

The numbers in the response are calculated here. A price sent by the browser is ignored.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.db.database import get_db
from app.models.business import Business
from app.models.ops import PlatformSetting
from app.models.provider import ProviderProfile
from app.models.user import User
from app.services.catalogue import (
    MENU_PREFIX,
    business_menu,
    get_catalogue,
    get_provider_menu,
    price_override,
)
from app.services.pricing_engine import pricing_engine

router = APIRouter(tags=["pricing"])

_NAMES = {
    "domestic": "Domestic",
    "car_wash": "Car wash",
    "car": "Car wash",
    "cosmetics": "Cosmetic",
    "cosmetic": "Cosmetic",
    "beauty": "Cosmetic",
}


class EstimateBody(BaseModel):
    category: str
    details: dict = {}
    provider_user_id: Optional[int] = None


def _kind(category: str) -> str:
    name = _NAMES.get(category.strip().lower(), category)
    lowered = name.lower()
    if "car" in lowered:
        return "car_wash"
    if "domestic" in lowered or "clean" in lowered:
        return "domestic"
    return "cosmetics"


@router.get("/api/directory")
async def directory(db: AsyncSession = Depends(get_db)):
    """People and businesses that actually exist. No sample shops."""
    items = []
    profiles = await db.execute(select(ProviderProfile))
    for profile in profiles.scalars().all():
        person = await db.get(User, profile.user_id)
        if not person or not person.is_active:
            continue
        status_name = profile.verification_status.value if profile.verification_status else "PENDING"
        items.append({
            "id": f"provider-{person.id}",
            "type": "individual",
            "name": profile.business_name or f"{person.first_name} {person.last_name}".strip(),
            "location": profile.service_area or "South Africa",
            "rating": profile.average_rating or "0.0",
            "tag": status_name,
            "image": profile.profile_image_url,
            "description": profile.bio or "",
            "offersHomeService": True,
            "offersInStore": False,
        })
    businesses = await db.execute(select(Business))
    for business in businesses.scalars().all():
        items.append({
            "id": f"business-{business.id}",
            "type": "business",
            "name": business.name,
            "location": business.location or "South Africa",
            "rating": business.average_rating or "0.0",
            "tag": "Laundry" if business.is_laundry_partner and business.laundry_approved else (business.kyb_status or "BUSINESS"),
            "image": business.logo_url,
            "description": business.description or "",
            "offersHomeService": True,
            "offersInStore": True,
        })
    return items


@router.get("/api/catalogue")
async def catalogue(db: AsyncSession = Depends(get_db)):
    """Public launch menu. Prices are the saved catalogue, or the launch defaults."""
    return await get_catalogue(db)


@router.post("/api/pricing/estimate")
async def estimate(body: EstimateBody, db: AsyncSession = Depends(get_db)):
    config = await get_catalogue(db)
    kind = _kind(body.category)
    provider_price, provider_type = await price_override(db, body.provider_user_id, body.details or {}, kind)
    try:
        result = pricing_engine.calculate_price(
            pricing_type="SIZE",
            booking_details=body.details or {},
            provider_price=provider_price,
            category_name=_NAMES.get(body.category.strip().lower(), body.category),
            catalogue=config,
            provider_type=provider_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "service_value": str(result.base_price),
        "travel_fee": str(result.travel_fee),
        "booking_fee": str(result.booking_fee),
        "customer_total": str(result.customer_total),
        "requires_quote": result.requires_quote,
        "commission_percent": str(result.commission_percent),
        "provider_gross": str(result.provider_gross),
        "currency": "ZAR",
        "catalogue_version": result.catalogue_version,
        "breakdown": result.breakdown,
    }


@router.get("/api/pricing/providers")
async def providers_for_service(service_key: str, db: AsyncSession = Depends(get_db)):
    """Providers and businesses that have published a price for this service."""
    found = []
    rows = await db.execute(select(PlatformSetting).where(PlatformSetting.key.like(f"{MENU_PREFIX}%")))
    for row in rows.scalars().all():
        menu = await get_provider_menu(db, int(row.key.split(":")[1]))
        price = menu["prices"].get(service_key)
        if not price:
            continue
        user_id = int(row.key.split(":")[1])
        person = await db.get(User, user_id)
        if not person:
            continue
        profile_row = await db.execute(select(ProviderProfile).where(ProviderProfile.user_id == user_id))
        profile = profile_row.scalar_one_or_none()
        found.append({
            "user_id": user_id,
            "name": f"{person.first_name} {person.last_name}".strip(),
            "kind": "provider",
            "price": price,
            "rating": profile.average_rating if profile else "0.0",
            "reviews": profile.total_ratings if profile else 0,
            "verified": profile.verification_status.value if profile else "PENDING",
            "area": profile.service_area if profile else None,
            "photo": profile.profile_image_url if profile else None,
        })
    businesses = await db.execute(select(Business))
    for business in businesses.scalars().all():
        price = business_menu(business.packages)["prices"].get(service_key)
        if not price:
            continue
        found.append({
            "user_id": business.owner_user_id,
            "name": business.name,
            "kind": "business",
            "price": price,
            "rating": business.average_rating,
            "reviews": business.completed_jobs,
            "verified": business.kyb_status,
            "area": business.location,
            "photo": business.logo_url,
        })
    return found
