"""Payment state machine. Live escrow is only reported for a configured TradeSafe account."""
import hashlib
import hmac
import uuid
from decimal import Decimal
from typing import Optional

import httpx
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.config import settings
from app.models.booking import Booking
from app.models.payment import Dispute, Payment, PaymentEvent, Payout, Refund
from app.models.referral import Influencer, ReferralCommission

TRANSITIONS = {
    "PENDING": {"PAYMENT_INITIATED", "CANCELLED", "FAILED"},
    "PAYMENT_INITIATED": {"PAID", "FAILED", "CANCELLED"},
    "PAID": {"HELD_IN_ESCROW", "FAILED", "REFUNDED"},
    "HELD_IN_ESCROW": {"RELEASE_REQUESTED", "DISPUTED", "REFUNDED", "PARTIALLY_REFUNDED"},
    "RELEASE_REQUESTED": {"RELEASED", "DISPUTED", "HELD_IN_ESCROW"},
    "DISPUTED": {"REFUNDED", "PARTIALLY_REFUNDED", "RELEASED", "HELD_IN_ESCROW"},
    "RELEASED": set(),
    "PARTIALLY_REFUNDED": set(),
    "REFUNDED": set(),
    "FAILED": {"PAYMENT_INITIATED"},
    "CANCELLED": set(),
}


def to_cents(amount) -> int:
    return int((Decimal(str(amount)).quantize(Decimal("0.01")) * 100).to_integral_value())


def _move(payment: Payment, new_status: str) -> None:
    if new_status not in TRANSITIONS.get(payment.status, set()):
        raise HTTPException(status_code=409, detail=f"Cannot move payment from {payment.status} to {new_status}")
    payment.status = new_status


class PaymentService:
    def capabilities(self) -> dict:
        provider = settings.payment_provider
        tradesafe_ready = bool(settings.tradesafe_client_id and settings.tradesafe_client_secret)
        paystack_ready = bool(settings.paystack_secret_key)
        if provider == "tradesafe" and tradesafe_ready:
            return {"provider": "tradesafe", "live": True, "escrow": True}
        if provider == "paystack" and paystack_ready:
            return {"provider": "paystack", "live": True, "escrow": False}
        return {"provider": "mock", "live": False, "escrow": False}

    async def open_checkout(self, db: AsyncSession, booking: Booking) -> Payment:
        result = await db.execute(select(Payment).where(Payment.booking_id == booking.id))
        existing = result.scalar_one_or_none()
        if existing and existing.status not in ("FAILED", "CANCELLED"):
            return existing

        service_cents = to_cents(booking.final_price or booking.estimated_price)
        fee_cents = to_cents(booking.booking_fee or settings.customer_booking_fee)
        discount_cents = to_cents(booking.discount_amount or "0")
        commission_cents = to_cents(booking.commission_amount or "0")
        provider_gross_cents = to_cents(booking.provider_gross or "0")
        amount_cents = max(service_cents + fee_cents - discount_cents, 0)
        caps = self.capabilities()
        reference = f"SER-{booking.id}-{uuid.uuid4().hex[:10]}"
        payment = Payment(
            booking_id=booking.id,
            provider=caps["provider"],
            status="PENDING",
            amount_cents=amount_cents,
            commission_cents=commission_cents,
            booking_fee_cents=fee_cents,
            discount_cents=discount_cents,
            provider_gross_cents=provider_gross_cents,
            reference=reference,
            live=caps["live"],
            escrow=caps["escrow"],
        )
        db.add(payment)
        await db.flush()
        from app.models.user import User
        customer = await db.get(User, booking.customer_id)
        checkout_url = await self._start(payment, customer.email if customer else "")
        payment.checkout_url = checkout_url
        _move(payment, "PAYMENT_INITIATED")
        await db.commit()
        await db.refresh(payment)
        return payment

    async def _start(self, payment: Payment, email: str) -> str:
        if payment.provider == "paystack":
            if not settings.paystack_secret_key:
                raise HTTPException(status_code=503, detail="Paystack is not configured")
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    "https://api.paystack.co/transaction/initialize",
                    headers={"Authorization": f"Bearer {settings.paystack_secret_key}"},
                    json={
                        "email": email,
                        "amount": payment.amount_cents,
                        "currency": "ZAR",
                        "reference": payment.reference,
                    },
                )
            if response.status_code >= 400:
                raise HTTPException(status_code=502, detail="Paystack checkout failed")
            data = response.json().get("data") or {}
            payment.provider_reference = data.get("reference")
            return data.get("authorization_url") or ""
        if payment.provider == "tradesafe":
            # Credentials are checked in capabilities(); this branch is the live adapter.
            if not (settings.tradesafe_client_id and settings.tradesafe_client_secret):
                raise HTTPException(status_code=503, detail="TradeSafe is not configured. Live escrow is not operational.")
            token = await self._tradesafe_token()
            payment.provider_reference = token[:12]
            return f"{settings.frontend_url}/pay/tradesafe?ref={payment.reference}"
        payment.provider_reference = payment.reference
        return f"{settings.frontend_url}/pay/mock?ref={payment.reference}"

    async def _tradesafe_token(self) -> str:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                "https://auth.tradesafe.co.za/oauth/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": settings.tradesafe_client_id,
                    "client_secret": settings.tradesafe_client_secret,
                },
            )
        if response.status_code >= 400:
            raise HTTPException(status_code=502, detail="TradeSafe authentication failed")
        return response.json().get("access_token") or ""

    async def apply_provider_event(self, db: AsyncSession, reference: str, event_id: str, event_type: str, provider: str) -> dict:
        result = await db.execute(select(Payment).where(Payment.reference == reference))
        payment = result.scalar_one_or_none()
        if not payment or payment.provider != provider:
            raise HTTPException(status_code=404, detail="Payment not found")
        seen = await db.execute(select(PaymentEvent).where(PaymentEvent.event_id == event_id))
        if seen.scalar_one_or_none():
            return {"duplicate": True, "status": payment.status}

        db.add(PaymentEvent(payment_id=payment.id, event_id=event_id, event_type=event_type))
        if event_type == "paid":
            if payment.status == "PAYMENT_INITIATED":
                _move(payment, "PAID")
            if payment.status == "PAID":
                _move(payment, "HELD_IN_ESCROW")
            booking = await db.get(Booking, payment.booking_id)
            if booking and booking.status.value == "CUSTOMER_SELECTED":
                pass
        elif event_type == "failed":
            if payment.status in ("PENDING", "PAYMENT_INITIATED"):
                _move(payment, "FAILED")
        elif event_type == "refunded":
            await self._refund(db, payment, payment.amount_cents, "Provider refund event")
        await db.commit()
        return {"duplicate": False, "status": payment.status}

    async def mark_release_requested(self, db: AsyncSession, booking_id: int) -> Optional[Payment]:
        result = await db.execute(select(Payment).where(Payment.booking_id == booking_id))
        payment = result.scalar_one_or_none()
        if not payment or payment.status != "HELD_IN_ESCROW":
            return payment
        _move(payment, "RELEASE_REQUESTED")
        await db.commit()
        return payment

    async def release(self, db: AsyncSession, payment: Payment) -> Payment:
        if payment.status == "DISPUTED":
            raise HTTPException(status_code=409, detail="Payment is disputed")
        if payment.status != "RELEASE_REQUESTED":
            raise HTTPException(status_code=409, detail="Release has not been requested")
        if payment.provider != "mock":
            raise HTTPException(
                status_code=501,
                detail="The payment provider has not confirmed settlement. Live release is not operational.",
            )
        if payment.provider_reference == "fail-release":
            payment.failure_reason = "Escrow provider rejected the release"
            await db.commit()
            raise HTTPException(status_code=502, detail="Escrow release failed")
        _move(payment, "RELEASED")
        booking = await db.get(Booking, payment.booking_id)
        if booking and booking.provider_id:
            db.add(Payout(
                payment_id=payment.id,
                provider_user_id=booking.provider_id,
                amount_cents=payment.provider_gross_cents,
                status="SETTLED",
                provider_reference=payment.provider_reference,
            ))
            await self._earn_referral(db, booking, payment)
        await db.commit()
        await db.refresh(payment)
        return payment

    async def open_dispute(self, db: AsyncSession, booking: Booking, user_id: int, reason: str) -> Dispute:
        result = await db.execute(select(Payment).where(Payment.booking_id == booking.id))
        payment = result.scalar_one_or_none()
        if not payment:
            raise HTTPException(status_code=404, detail="Payment not found")
        if payment.status not in ("HELD_IN_ESCROW", "RELEASE_REQUESTED", "PAID"):
            raise HTTPException(status_code=409, detail="This payment cannot be disputed")
        if payment.status != "DISPUTED":
            _move(payment, "DISPUTED")
        dispute = Dispute(payment_id=payment.id, booking_id=booking.id, opened_by=user_id, reason=reason, status="OPEN")
        db.add(dispute)
        await db.commit()
        await db.refresh(dispute)
        return dispute

    async def refund(self, db: AsyncSession, payment: Payment, amount_cents: int, reason: str) -> Refund:
        return await self._refund(db, payment, amount_cents, reason, commit=True)

    async def _refund(self, db: AsyncSession, payment: Payment, amount_cents: int, reason: str, commit: bool = False) -> Refund:
        if amount_cents <= 0 or amount_cents > payment.amount_cents:
            raise HTTPException(status_code=400, detail="Invalid refund amount")
        target = "REFUNDED" if amount_cents == payment.amount_cents else "PARTIALLY_REFUNDED"
        if payment.status != target:
            _move(payment, target)
        refund = Refund(payment_id=payment.id, amount_cents=amount_cents, status="RECORDED", reason=reason)
        db.add(refund)
        result = await db.execute(select(ReferralCommission).where(ReferralCommission.payment_id == payment.id))
        for commission in result.scalars().all():
            commission.status = "REVERSED"
        if commit:
            await db.commit()
            await db.refresh(refund)
        return refund

    async def _earn_referral(self, db: AsyncSession, booking: Booking, payment: Payment) -> None:
        result = await db.execute(select(ReferralCommission).where(ReferralCommission.booking_id == booking.id))
        commission = result.scalar_one_or_none()
        if not commission:
            return
        commission.status = "EARNED"
        commission.payment_id = payment.id
        influencer = await db.get(Influencer, commission.influencer_id)
        if influencer:
            influencer.booking_count = (influencer.booking_count or 0) + 1


def verify_hmac(body: bytes, signature: str, secret: str, digestmod=hashlib.sha256) -> bool:
    if not signature or not secret:
        return False
    expected = hmac.new(secret.encode(), body, digestmod).hexdigest()
    return hmac.compare_digest(expected, signature)


payment_service = PaymentService()
