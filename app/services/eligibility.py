"""Who may see a request. Filtering happens here, not in the client."""
from typing import List, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.models.booking import BidStatus, Booking
from app.models.provider import ProviderProfile, ProviderService, VerificationStatus
from app.services.request_matching import request_matcher


def is_verified(profile: Optional[ProviderProfile]) -> bool:
    if not profile:
        return False
    if (profile.kyc_status or "") == "VERIFIED":
        return True
    status = profile.verification_status
    value = status.value if isinstance(status, VerificationStatus) else status
    return value == "VERIFIED"


async def profile_for_user(db: AsyncSession, user_id: int) -> Optional[ProviderProfile]:
    result = await db.execute(select(ProviderProfile).where(ProviderProfile.user_id == user_id))
    return result.scalar_one_or_none()


async def service_ids_for_provider(db: AsyncSession, user_id: int) -> List[int]:
    profile = await profile_for_user(db, user_id)
    if not profile:
        return []
    result = await db.execute(
        select(ProviderService.service_id).where(
            (ProviderService.provider_id == profile.id) & (ProviderService.is_active == True)
        )
    )
    ids = [row[0] for row in result.fetchall()]
    if ids:
        return ids
    # shortcut: rows created before provider_services.provider_id pointed at the profile
    legacy = await db.execute(
        select(ProviderService.service_id).where(
            (ProviderService.provider_id == user_id) & (ProviderService.is_active == True)
        )
    )
    return [row[0] for row in legacy.fetchall()]


async def eligible_requests(db: AsyncSession, user_id: int) -> List[Booking]:
    profile = await profile_for_user(db, user_id)
    if not is_verified(profile):
        return []
    service_ids = await service_ids_for_provider(db, user_id)
    if not service_ids:
        return []
    result = await db.execute(
        select(Booking).where(
            Booking.service_id.in_(service_ids),
            Booking.bid_status.in_([BidStatus.OPEN_FOR_BIDS, BidStatus.BIDS_RECEIVED]),
            Booking.provider_id.is_(None),
        ).order_by(Booking.created_at.desc())
    )
    bookings = []
    for booking in result.scalars().all():
        if request_matcher._is_within_service_area(
            booking.requested_latitude,
            booking.requested_longitude,
            profile.service_area_latitude,
            profile.service_area_longitude,
            profile.service_area_radius_km,
        ):
            bookings.append(booking)
    return bookings
