"""Checkout, webhooks, disputes and release. Release never trusts the browser alone."""
import hashlib

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user, require_roles
from app.db.database import get_db
from app.models.booking import Booking
from app.models.payment import Payment
from app.models.user import User
from app.services.payments import payment_service, verify_hmac

router = APIRouter(prefix="/api/payments", tags=["payments"])


class DisputeBody(BaseModel):
    reason: str


class MockEvent(BaseModel):
    reference: str
    event_id: str
    event_type: str  # paid, failed, refunded


@router.get("/config")
async def payment_config():
    return payment_service.capabilities()


@router.post("/bookings/{booking_id}/checkout")
async def checkout(booking_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    booking = await db.get(Booking, booking_id)
    if not booking or booking.customer_id != user.id:
        raise HTTPException(status_code=404, detail="Booking not found")
    if not booking.provider_id:
        raise HTTPException(status_code=400, detail="Select a provider before paying")
    payment = await payment_service.open_checkout(db, booking)
    return _payment(payment)


@router.post("/webhooks/mock")
async def mock_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    raw = await request.body()
    signature = request.headers.get("x-mock-signature", "")
    if not verify_hmac(raw, signature, settings.webhook_secret):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    body = MockEvent.model_validate_json(raw)
    return await payment_service.apply_provider_event(db, body.reference, body.event_id, body.event_type, "mock")


@router.post("/webhooks/paystack")
async def paystack_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    raw = await request.body()
    signature = request.headers.get("x-paystack-signature", "")
    if not verify_hmac(raw, signature, settings.paystack_secret_key, hashlib.sha512):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    payload = await request.json()
    data = payload.get("data") or {}
    event = payload.get("event")
    event_type = "paid" if event == "charge.success" else "failed"
    event_id = str(data.get("id") or data.get("reference"))
    return await payment_service.apply_provider_event(db, data.get("reference", ""), event_id, event_type, "paystack")


@router.post("/bookings/{booking_id}/dispute")
async def dispute(booking_id: int, body: DisputeBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    booking = await db.get(Booking, booking_id)
    if not booking or booking.customer_id != user.id:
        raise HTTPException(status_code=404, detail="Booking not found")
    record = await payment_service.open_dispute(db, booking, user.id, body.reason)
    booking.status = booking.status.__class__.DISPUTED
    await db.commit()
    return {"id": record.id, "status": record.status}


@router.post("/{payment_id}/release")
async def release(payment_id: int, user: User = Depends(require_roles("ADMIN")), db: AsyncSession = Depends(get_db)):
    payment = await db.get(Payment, payment_id)
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")
    if payment.status == "HELD_IN_ESCROW":
        await payment_service.mark_release_requested(db, payment.booking_id)
        await db.refresh(payment)
    payment = await payment_service.release(db, payment)
    return _payment(payment)


def _payment(payment: Payment) -> dict:
    return {
        "id": payment.id,
        "booking_id": payment.booking_id,
        "status": payment.status,
        "provider": payment.provider,
        "live": payment.live,
        "escrow": payment.escrow,
        "amount_cents": payment.amount_cents,
        "currency": payment.currency,
        "reference": payment.reference,
        "checkout_url": payment.checkout_url,
        "failure_reason": payment.failure_reason,
    }
