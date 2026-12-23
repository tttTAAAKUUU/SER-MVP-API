"""Central transactional email. One sender, logged attempts, no keys in responses."""
import asyncio
import logging
import re
from typing import Optional

import resend
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ops import EmailLog

logger = logging.getLogger("ser.email")
_SECRET = re.compile(r"re_[A-Za-z0-9_]+")


def _layout(title: str, inner: str) -> str:
    return f"""<!DOCTYPE html>
<html><body style="margin:0;background:#f4f4f5;font-family:Arial,Helvetica,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="100%" style="max-width:560px;background:#ffffff;border:4px solid #111;">
<tr><td style="background:#111;color:#fff;padding:16px 20px;font-weight:800;letter-spacing:1px;">SER</td></tr>
<tr><td style="padding:24px;color:#111;font-size:15px;line-height:1.5;">
<h1 style="font-size:22px;margin:0 0 12px;">{title}</h1>
{inner}
<p style="color:#666;font-size:12px;margin-top:24px;">SER · services at home, South Africa</p>
</td></tr></table></td></tr></table></body></html>"""


def _button(url: str, label: str) -> str:
    return (
        f'<p><a href="{url}" style="display:inline-block;background:#1B91D7;color:#fff;'
        f'padding:12px 18px;text-decoration:none;font-weight:700;">{label}</a></p>'
    )


def render_template(template: str, **kwargs) -> tuple[str, str]:
    url = kwargs.get("url", "")
    name = kwargs.get("name", "there")
    templates = {
        "email_verification": ("Verify your SER email", _layout("Verify your email", f"<p>Hi {name}, confirm this address to book and take jobs on SER.</p>{_button(url, 'Verify email')}")),
        "password_reset": ("Reset your SER password", _layout("Reset your password", f"<p>Hi {name}, this link expires in one hour.</p>{_button(url, 'Reset password')}<p>If you did not ask for this, ignore the email.</p>")),
        "welcome": ("Welcome to SER", _layout("Welcome to SER", f"<p>Hi {name}, your account is ready.</p>")),
        "provider_registration": ("Provider application received", _layout("Provider registration", f"<p>Hi {name}, we received your provider profile. Verification is required before you can accept jobs.</p>")),
        "kyc_submitted": ("Verification submitted", _layout("Verification submitted", "<p>We received your verification. Identity verification is not a criminal-record check.</p>")),
        "kyc_approved": ("You are verified", _layout("Verification approved", f"<p>Hi {name}, you can now bid on jobs that match your services.</p>")),
        "kyc_rejected": ("Verification needs another look", _layout("Verification not approved", f"<p>Hi {name}, {kwargs.get('reason', 'please resubmit your details.')}</p>")),
        "business_registration": ("Business account created", _layout("Business registration", f"<p>Hi {name}, {kwargs.get('business_name', 'your business')} is registered.</p>")),
        "employee_invitation": ("You are invited to a SER business", _layout("Join your team", f"<p>{kwargs.get('business_name', 'A business')} invited you as {kwargs.get('role_name', 'an employee')}.</p>{_button(url, 'Accept invitation')}")),
        "employee_activated": ("Employee account active", _layout("You are on the team", f"<p>Hi {name}, your employee dashboard is ready.</p>")),
        "new_service_request": ("New service request", _layout("New request", f"<p>{kwargs.get('summary', 'A customer posted a request in your service area.')}</p>")),
        "new_bid": ("New bid on your request", _layout("New bid", f"<p>{kwargs.get('summary', 'A provider bid on your request.')}</p>")),
        "provider_selected": ("You were selected", _layout("Booking confirmed", f"<p>{kwargs.get('summary', 'A customer selected you. Payment must clear before the job is confirmed.')}</p>")),
        "booking_reminder": ("Booking reminder", _layout("Upcoming booking", f"<p>{kwargs.get('summary', 'You have an upcoming booking.')}</p>")),
        "booking_status": ("Booking update", _layout("Booking update", f"<p>{kwargs.get('summary', 'A booking status changed.')}</p>")),
        "payment_confirmation": ("Payment received", _layout("Payment confirmed", f"<p>{kwargs.get('summary', 'Your payment is held for release after the job is confirmed.')}</p>")),
        "refund": ("Refund update", _layout("Refund", f"<p>{kwargs.get('summary', 'A refund was recorded.')}</p>")),
        "dispute": ("Dispute opened", _layout("Dispute", f"<p>{kwargs.get('summary', 'A dispute was opened on a booking.')}</p>")),
        "review_request": ("How was the service?", _layout("Leave a review", f"<p>{kwargs.get('summary', 'Your booking is complete. A review helps the next customer.')}</p>")),
        "referral": ("Referral update", _layout("Referral", f"<p>{kwargs.get('summary', 'There is an update on your referral.')}</p>")),
        "driver_registration": ("Driver application received", _layout("Driver registration", f"<p>Hi {name}, complete onboarding. SER must verify you before you can accept jobs.</p>")),
        "laundry_order": ("Laundry order update", _layout("Laundry update", f"<p>{kwargs.get('summary', 'Your laundry order was updated.')}</p>")),
    }
    if template not in templates:
        raise ValueError(f"Unknown email template: {template}")
    return templates[template]


def public_app_url(role: Optional[str] = None) -> str:
    wanted = (role or "").upper()
    if wanted == "PROVIDER":
        return settings.dashboard_url.rstrip("/")
    if wanted in {"BUSINESS", "EMPLOYEE"}:
        return settings.store_portal_url.rstrip("/")
    return settings.frontend_url.rstrip("/")


def send_verification_email(recipient: str, verification_url: str):
    """Backward-compatible helper used by older callers."""
    subject, html = render_template("email_verification", url=verification_url, name="there")
    return _deliver(recipient, subject, html)


def _safe_error(exc: Exception) -> str:
    text = _SECRET.sub("[redacted]", f"{type(exc).__name__}: {exc}")
    return text[:300]


def _result_id(result) -> Optional[str]:
    if result is None:
        return None
    if isinstance(result, dict):
        if result.get("skipped"):
            return None
        return result.get("id")
    return getattr(result, "id", None)


def _deliver(recipient: str, subject: str, html: str):
    if not settings.resend_api_key:
        return {"skipped": True}
    resend.api_key = settings.resend_api_key
    result = resend.Emails.send({
        "from": settings.email_from,
        "to": [recipient],
        "subject": subject,
        "html": html,
    })
    if not _result_id(result):
        raise RuntimeError("Resend did not return an email id")
    return result


async def send_email(db: Optional[AsyncSession], recipient: str, template: str, **kwargs) -> str:
    subject, html = render_template(template, **kwargs)
    status = "skipped"
    error = None
    attempts = 0
    if not settings.resend_api_key:
        error = "RESEND_API_KEY is not set"
        if settings.debug and kwargs.get("url"):
            logger.warning("Email skipped for %s (%s). Open %s", recipient, template, kwargs["url"])
    else:
        for attempt in range(1, 4):
            attempts = attempt
            try:
                await asyncio.to_thread(_deliver, recipient, subject, html)
                status = "sent"
                error = None
                break
            except Exception as exc:
                status = "failed"
                error = _safe_error(exc)
                logger.warning("Email %s to %s failed: %s", template, recipient, error)
                await asyncio.sleep(0.2 * attempt)
    if db is not None:
        db.add(EmailLog(recipient=recipient, template=template, status=status, attempts=max(attempts, 1), error=error))
        await db.commit()
    return status
