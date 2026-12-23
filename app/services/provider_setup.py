"""Attach catalogue services and seed a starter menu after provider onboarding."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.models.provider import ProviderProfile, ProviderService
from app.models.service import Service, ServiceCategory
from app.services.catalogue import get_catalogue, get_provider_menu, save_provider_menu

DOMAIN_SLUGS = {
    "cosmetics": "cosmetic",
    "cosmetic": "cosmetic",
    "grooming": "cosmetic",
    "personal care & wellness": "cosmetic",
    "personal care": "cosmetic",
    "hair": "cosmetic",
    "domestic": "domestic",
    "domestic & laundry": "domestic",
    "laundry": "domestic",
    "cleaning": "domestic",
    "car": "car",
    "carwash": "car",
    "car_wash": "car",
    "mobile car wash": "car",
    "training": "training",
    "fitness": "training",
    "fitness & training": "training",
}


def normalise_domain(value: str) -> str | None:
    return DOMAIN_SLUGS.get((value or "").strip().lower())


async def attach_domain_services(db: AsyncSession, user_id: int, domains: list[str]) -> list[int]:
    profile = (
        await db.execute(select(ProviderProfile).where(ProviderProfile.user_id == user_id))
    ).scalar_one_or_none()
    if not profile:
        profile = ProviderProfile(user_id=user_id, kyc_status="NOT_STARTED")
        db.add(profile)
        await db.flush()

    slugs = {slug for slug in (normalise_domain(item) for item in domains) if slug}
    if not slugs:
        return []

    categories = (
        await db.execute(select(ServiceCategory).where(ServiceCategory.slug.in_(list(slugs))))
    ).scalars().all()
    category_ids = [row.id for row in categories]
    if not category_ids:
        return []

    services = (
        await db.execute(
            select(Service).where(Service.category_id.in_(category_ids), Service.is_active == True)
        )
    ).scalars().all()

    existing = (
        await db.execute(select(ProviderService).where(ProviderService.provider_id == profile.id))
    ).scalars().all()
    have = {row.service_id for row in existing}
    attached = []
    for service in services:
        if service.id in have:
            attached.append(service.id)
            continue
        db.add(ProviderService(provider_id=profile.id, service_id=service.id, is_active=True))
        attached.append(service.id)
    await db.commit()
    return attached


def starter_menu_prices(catalogue: dict, domains: list[str]) -> dict[str, str]:
    slugs = {slug for slug in (normalise_domain(item) for item in domains) if slug}
    prices: dict[str, str] = {}
    if "cosmetic" in slugs:
        for items in (catalogue.get("cosmetics") or {}).get("categories", {}).values():
            for item in items:
                if item.get("price") and item.get("active") is not False:
                    prices[item["key"]] = str(item["price"])
    if "car" in slugs:
        car = catalogue.get("car_wash") or {}
        for package in car.get("packages") or []:
            for vehicle, price in (package.get("prices") or {}).items():
                if price:
                    prices[f"car:{package['key']}:{vehicle}"] = str(price)
    return prices


async def seed_menu_for_domains(db: AsyncSession, user_id: int, domains: list[str]) -> dict:
    current = (await get_provider_menu(db, user_id))["prices"]
    if current:
        return {"prices": current}
    prices = starter_menu_prices(await get_catalogue(db), domains)
    if not prices:
        return {"prices": {}}
    return await save_provider_menu(db, user_id, prices)
