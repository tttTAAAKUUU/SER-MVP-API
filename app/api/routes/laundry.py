"""Customer laundry requests and laundromat processing."""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.deps import require_roles, require_verified
from app.db.database import get_db
from app.models.business import Business
from app.models.driver import DeliveryJob, LaundryOrder, LaundryOrderStatus
from app.models.user import User
from app.services.catalogue import get_catalogue
from app.services.delivery import create_order, job_payload, laundromat_advance, staff_shop, trip_km
from app.services.laundry_pricing import price_laundry

router = APIRouter(prefix="/api/laundry", tags=["laundry"])


class OrderBody(BaseModel):
    laundromat_id: int
    collection_address: str
    collection_latitude: Optional[str] = None
    collection_longitude: Optional[str] = None
    bag_count: int = 0
    shoe_pair_count: int = 0
    bags: Optional[list] = None
    shoes: Optional[list] = None
    addons: Optional[dict] = None
    turnaround_hours: Optional[int] = None
    item_notes: Optional[str] = None
    special_instructions: Optional[str] = None
    requested_collection_at: Optional[datetime] = None


class PartnerBody(BaseModel):
    laundry_latitude: Optional[str] = None
    laundry_longitude: Optional[str] = None
    location: Optional[str] = None


class DisputeBody(BaseModel):
    reason: str


class ActionBody(BaseModel):
    action: str
    revised_quote: Optional[str] = None
    reason: Optional[str] = None
    received_bags: Optional[int] = None
    received_pairs: Optional[int] = None


class QuoteBody(BaseModel):
    approve: bool


class SettingsBody(BaseModel):
    laundry_daily_capacity: Optional[int] = None
    laundry_turnaround_hours: Optional[int] = None
    laundry_areas: Optional[list] = None
    laundry_prices: Optional[dict] = None
    working_hours: Optional[dict] = None
    location: Optional[str] = None
    laundry_latitude: Optional[str] = None
    laundry_longitude: Optional[str] = None


class RateBody(BaseModel):
    rating: int


def _order_out(order: LaundryOrder, partner_view: bool = False) -> dict:
    data = {
        "id": order.id,
        "status": order.status,
        "collection_address": order.collection_address,
        "collection_latitude": order.collection_latitude,
        "collection_longitude": order.collection_longitude,
        "laundromat_address": order.laundromat_address,
        "laundromat_latitude": order.laundromat_latitude,
        "laundromat_longitude": order.laundromat_longitude,
        "bag_count": order.bag_count,
        "shoe_pair_count": order.shoe_pair_count,
        "item_notes": order.item_notes,
        "special_instructions": order.special_instructions,
        "requested_collection_at": order.requested_collection_at.isoformat(),
        "agreed_price": order.agreed_price,
        "price_breakdown": order.price_breakdown or {},
        "bags": order.bags or [],
        "shoes": order.shoes or [],
        "addons": order.addons or {},
        "requires_quote": bool(order.requires_quote),
        "revised_quote": order.revised_quote,
        "quote_status": order.quote_status,
        "turnaround_hours": order.turnaround_hours,
        "collection_job_id": order.collection_job_id,
        "return_job_id": order.return_job_id,
        "dispute_reason": order.dispute_reason,
        "customer_rating": order.customer_rating,
    }
    if partner_view:
        data["customer_id"] = None
    return data


@router.get("/partners")
async def partners(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Business).where(Business.is_laundry_partner == True, Business.laundry_approved == True))
    return [{"id": row.id, "name": row.name, "location": row.location, "turnaround_hours": row.laundry_turnaround_hours} for row in result.scalars().all()]


@router.get("/catalogue")
async def laundry_catalogue_public(db: AsyncSession = Depends(get_db)):
    catalogue = await get_catalogue(db)
    return catalogue.get("laundry") or {}


@router.post("/estimate")
async def estimate(body: OrderBody, db: AsyncSession = Depends(get_db)):
    catalogue = await get_catalogue(db)
    shop = await db.get(Business, body.laundromat_id)
    km, routed = (None, False)
    if shop:
        km, routed = await trip_km(body.collection_latitude, body.collection_longitude, shop.laundry_latitude, shop.laundry_longitude)
    try:
        return price_laundry(
            catalogue, body.model_dump(), km, (shop.laundry_prices if shop else None) or {},
            road=km is not None,
            distance_source=("routing_api" if routed else "straight_line_x_1.3") if km is not None else "unavailable",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/partner")
async def become_partner(body: PartnerBody, user: User = Depends(require_roles("BUSINESS")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Business).where(Business.owner_user_id == user.id))
    shop = result.scalar_one_or_none()
    if not shop:
        raise HTTPException(status_code=404, detail="Business not found")
    shop.is_laundry_partner = True
    shop.laundry_approved = True
    if body.location:
        shop.location = body.location
    if body.laundry_latitude:
        shop.laundry_latitude = body.laundry_latitude
    if body.laundry_longitude:
        shop.laundry_longitude = body.laundry_longitude
    await db.commit()
    return {"id": shop.id, "is_laundry_partner": True, "laundry_approved": True, "location": shop.location}


@router.post("/orders")
async def place_order(body: OrderBody, user: User = Depends(require_roles("CUSTOMER")), db: AsyncSession = Depends(get_db)):
    require_verified(user)
    if not body.collection_address.strip():
        raise HTTPException(status_code=400, detail="Collection address is required")
    if not body.requested_collection_at:
        raise HTTPException(status_code=400, detail="Pickup date and time are required")
    order = await create_order(db, user, body.model_dump())
    return _order_out(order)


@router.get("/orders")
async def my_orders(user: User = Depends(require_roles("CUSTOMER")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(LaundryOrder).where(LaundryOrder.customer_id == user.id).order_by(LaundryOrder.created_at.desc()))
    return [_order_out(row) for row in result.scalars().all()]


@router.get("/orders/{order_id}")
async def order_detail(order_id: int, user: User = Depends(require_roles("CUSTOMER", "BUSINESS", "EMPLOYEE", "ADMIN")), db: AsyncSession = Depends(get_db)):
    order = await db.get(LaundryOrder, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if user.has_role("CUSTOMER") and order.customer_id != user.id and not user.has_role("ADMIN"):
        raise HTTPException(status_code=404, detail="Order not found")
    if (user.has_role("BUSINESS") or user.has_role("EMPLOYEE")) and not user.has_role("ADMIN"):
        shop = await staff_shop(db, user)
        if shop.id != order.laundromat_id:
            raise HTTPException(status_code=404, detail="Order not found")
    jobs = []
    for job_id in (order.collection_job_id, order.return_job_id):
        if job_id:
            job = await db.get(DeliveryJob, job_id)
            if job:
                payload = await job_payload(db, job, user, detail=True)
                payload.pop("customer_phone", None)
                jobs.append(payload)
    data = _order_out(order, partner_view=user.has_role("BUSINESS") or user.has_role("EMPLOYEE"))
    data["jobs"] = jobs
    return data


@router.post("/orders/{order_id}/dispute")
async def dispute(order_id: int, body: DisputeBody, user: User = Depends(require_roles("CUSTOMER")), db: AsyncSession = Depends(get_db)):
    order = await db.get(LaundryOrder, order_id)
    if not order or order.customer_id != user.id:
        raise HTTPException(status_code=404, detail="Order not found")
    if not body.reason.strip():
        raise HTTPException(status_code=400, detail="Describe the dispute")
    order.status = LaundryOrderStatus.DISPUTED.value
    order.dispute_reason = body.reason.strip()
    await db.commit()
    return _order_out(order)


@router.post("/orders/{order_id}/quote")
async def decide_quote(order_id: int, body: QuoteBody, user: User = Depends(require_roles("CUSTOMER")), db: AsyncSession = Depends(get_db)):
    order = await db.get(LaundryOrder, order_id)
    if not order or order.customer_id != user.id:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.quote_status not in {"PENDING", "REVISED"}:
        raise HTTPException(status_code=400, detail="There is no quote waiting for approval")
    if body.approve:
        if order.revised_quote:
            order.agreed_price = order.revised_quote
            breakdown = dict(order.price_breakdown or {})
            breakdown["total"] = order.revised_quote
            breakdown["approved_extra"] = order.revised_quote
            order.price_breakdown = breakdown
        order.quote_status = "APPROVED"
        order.status = LaundryOrderStatus.REQUESTED.value
        order.requires_quote = False
    else:
        order.quote_status = "DECLINED"
        order.status = LaundryOrderStatus.CANCELLED.value
    await db.commit()
    return _order_out(order)


@router.post("/orders/{order_id}/confirm")
async def confirm_delivery(order_id: int, user: User = Depends(require_roles("CUSTOMER")), db: AsyncSession = Depends(get_db)):
    order = await db.get(LaundryOrder, order_id)
    if not order or order.customer_id != user.id:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != LaundryOrderStatus.DELIVERED.value:
        raise HTTPException(status_code=400, detail="Confirm after the driver completes delivery")
    order.status = LaundryOrderStatus.COMPLETED.value
    order.customer_confirmed_at = datetime.utcnow()
    await db.commit()
    return _order_out(order)


@router.post("/orders/{order_id}/rate")
async def rate_order(order_id: int, body: RateBody, user: User = Depends(require_roles("CUSTOMER")), db: AsyncSession = Depends(get_db)):
    order = await db.get(LaundryOrder, order_id)
    if not order or order.customer_id != user.id:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != LaundryOrderStatus.COMPLETED.value:
        raise HTTPException(status_code=400, detail="Rate the order after you confirm delivery")
    if body.rating < 1 or body.rating > 5:
        raise HTTPException(status_code=400, detail="Rating must be 1 to 5")
    order.customer_rating = body.rating
    await db.commit()
    return _order_out(order)


@router.get("/partner/orders")
async def partner_orders(user: User = Depends(require_roles("BUSINESS", "EMPLOYEE")), db: AsyncSession = Depends(get_db)):
    shop = await staff_shop(db, user)
    result = await db.execute(select(LaundryOrder).where(LaundryOrder.laundromat_id == shop.id).order_by(LaundryOrder.created_at.desc()))
    rows = []
    for order in result.scalars().all():
        item = _order_out(order, partner_view=True)
        collection = await db.get(DeliveryJob, order.collection_job_id) if order.collection_job_id else None
        item["collection_status"] = collection.status if collection else None
        item["bag_count"] = collection.bag_count if collection and collection.bag_count is not None else order.bag_count
        rows.append(item)
    return rows


@router.post("/partner/orders/{order_id}")
async def partner_action(order_id: int, body: ActionBody, user: User = Depends(require_roles("BUSINESS", "EMPLOYEE")), db: AsyncSession = Depends(get_db)):
    order = await db.get(LaundryOrder, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if body.action == "revise_quote":
        shop = await staff_shop(db, user, operate=True)
        if shop.id != order.laundromat_id:
            raise HTTPException(status_code=403, detail="You cannot update this laundry order")
        if not body.revised_quote:
            raise HTTPException(status_code=400, detail="Enter the revised quote")
        order.revised_quote = body.revised_quote
        order.quote_status = "REVISED"
        order.status = LaundryOrderStatus.AWAITING_QUOTE.value
        await db.commit()
        return _order_out(order, partner_view=True)
    if body.action == "record_counts":
        shop = await staff_shop(db, user, operate=True)
        if shop.id != order.laundromat_id:
            raise HTTPException(status_code=403, detail="You cannot update this laundry order")
        if body.received_bags is not None:
            order.bag_count = body.received_bags
        if body.received_pairs is not None:
            order.shoe_pair_count = body.received_pairs
        await db.commit()
        return _order_out(order, partner_view=True)
    order = await laundromat_advance(db, user, order, body.action)
    return _order_out(order, partner_view=True)


@router.get("/partner/overview")
async def partner_overview(user: User = Depends(require_roles("BUSINESS", "EMPLOYEE")), db: AsyncSession = Depends(get_db)):
    shop = await staff_shop(db, user)
    rows = (await db.execute(select(LaundryOrder).where(LaundryOrder.laundromat_id == shop.id))).scalars().all()
    def count(*statuses):
        return sum(1 for row in rows if row.status in statuses)
    completed = [row for row in rows if row.status == LaundryOrderStatus.COMPLETED.value]
    rated = [row.customer_rating for row in rows if row.customer_rating]
    return {
        "incoming": count(LaundryOrderStatus.REQUESTED.value, LaundryOrderStatus.AWAITING_QUOTE.value),
        "awaiting_acceptance": count(LaundryOrderStatus.REQUESTED.value),
        "processing": count(LaundryOrderStatus.AT_LAUNDROMAT.value, LaundryOrderStatus.CLEANING.value, LaundryOrderStatus.DROPPED_OFF.value),
        "ready": count(LaundryOrderStatus.READY_FOR_RETURN.value, LaundryOrderStatus.RETURNING.value),
        "completed": len(completed),
        "cancelled_or_disputed": count(LaundryOrderStatus.CANCELLED.value, LaundryOrderStatus.DISPUTED.value, LaundryOrderStatus.ISSUE.value, LaundryOrderStatus.FAILED_DELIVERY.value),
        "bags": sum(row.bag_count or 0 for row in rows),
        "pairs": sum(row.shoe_pair_count or 0 for row in rows),
        "acceptance_rate": None if not rows else round(100 * sum(1 for row in rows if row.status != LaundryOrderStatus.CANCELLED.value) / len(rows), 1),
        "completion_rate": None if not rows else round(100 * len(completed) / len(rows), 1),
        "average_rating": None if not rated else round(sum(rated) / len(rated), 1),
        "revenue": f"{sum(float(row.agreed_price or 0) for row in completed):.2f}",
        "revenue_note": "Completed laundry order totals.",
        "laundry_approved": bool(shop.laundry_approved),
        "daily_capacity": shop.laundry_daily_capacity,
        "turnaround_hours": shop.laundry_turnaround_hours,
        "laundry_areas": shop.laundry_areas or [],
        "working_hours": shop.working_hours or {},
    }


@router.get("/partner/settings")
async def partner_settings(user: User = Depends(require_roles("BUSINESS", "EMPLOYEE")), db: AsyncSession = Depends(get_db)):
    shop = await staff_shop(db, user)
    return {
        "laundry_daily_capacity": shop.laundry_daily_capacity,
        "laundry_turnaround_hours": shop.laundry_turnaround_hours,
        "laundry_areas": shop.laundry_areas or [],
        "laundry_prices": shop.laundry_prices or {},
        "working_hours": shop.working_hours or {},
        "location": shop.location,
        "laundry_latitude": shop.laundry_latitude,
        "laundry_longitude": shop.laundry_longitude,
        "laundry_approved": bool(shop.laundry_approved),
        "is_laundry_partner": bool(shop.is_laundry_partner),
    }


@router.put("/partner/settings")
async def save_partner_settings(body: SettingsBody, user: User = Depends(require_roles("BUSINESS")), db: AsyncSession = Depends(get_db)):
    shop = await staff_shop(db, user, operate=True)
    if body.laundry_daily_capacity is not None:
        if body.laundry_daily_capacity < 1:
            raise HTTPException(status_code=400, detail="Daily capacity must be at least 1")
        shop.laundry_daily_capacity = body.laundry_daily_capacity
    if body.laundry_turnaround_hours is not None:
        shop.laundry_turnaround_hours = body.laundry_turnaround_hours
    if body.laundry_areas is not None:
        shop.laundry_areas = [str(area).strip() for area in body.laundry_areas if str(area).strip()]
    if body.laundry_prices is not None:
        shop.laundry_prices = body.laundry_prices
    if body.working_hours is not None:
        shop.working_hours = body.working_hours
    if body.location:
        shop.location = body.location
    if body.laundry_latitude:
        shop.laundry_latitude = body.laundry_latitude
    if body.laundry_longitude:
        shop.laundry_longitude = body.laundry_longitude
    await db.commit()
    return await partner_settings(user, db)
