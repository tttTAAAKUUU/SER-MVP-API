"""Application configuration"""
from pydantic import field_validator
from pydantic_settings import BaseSettings
from typing import Optional

LIVE_SITE = "https://ser-pi-eight.vercel.app"
LIVE_DASHBOARD = "https://ser-dashboard.vercel.app"
LIVE_STORE = "https://ser-store-portal.vercel.app"


class Settings(BaseSettings):
    """Application settings loaded from environment"""

    # Database
    database_url: str = "sqlite+aiosqlite:///./sir_dev.db"
    sqlalchemy_echo: bool = False

    # JWT
    secret_key: str = "your-secret-key-here-change-in-production"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    # App
    app_name: str = "SER"
    debug: bool = False
    api_version: str = "v1"

    # CORS
    allowed_origins: list[str] = [
        "http://localhost:3000",
        "http://localhost:3001",
    ]

    # Admin bootstrap. Leave password empty to skip auto-creation.
    admin_email: str = "admin@ser.local"
    admin_password: str = ""

    # Public app URL used in email links. Localhost is the dev default and is not a link a customer can open.
    frontend_url: str = LIVE_SITE
    dashboard_url: str = LIVE_DASHBOARD
    store_portal_url: str = LIVE_STORE

    @field_validator("frontend_url")
    @classmethod
    def use_live_site(cls, value: str) -> str:
        cleaned = (value or "").strip().rstrip("/")
        if not cleaned or "localhost" in cleaned or "127.0.0.1" in cleaned:
            return LIVE_SITE
        if not cleaned.startswith("http"):
            return f"https://{cleaned}"
        return cleaned

    @field_validator("dashboard_url")
    @classmethod
    def use_live_dashboard(cls, value: str) -> str:
        cleaned = (value or "").strip().rstrip("/")
        if not cleaned or "localhost" in cleaned or "127.0.0.1" in cleaned:
            return LIVE_DASHBOARD
        if not cleaned.startswith("http"):
            return f"https://{cleaned}"
        return cleaned

    @field_validator("store_portal_url")
    @classmethod
    def use_live_store(cls, value: str) -> str:
        cleaned = (value or "").strip().rstrip("/")
        if not cleaned or "localhost" in cleaned or "127.0.0.1" in cleaned:
            return LIVE_STORE
        if not cleaned.startswith("http"):
            return f"https://{cleaned}"
        return cleaned
    invitation_expire_hours: int = 168
    dispute_window_hours: int = 48

    # Email (Resend)
    resend_api_key: str = ""
    email_from: str = "SER <onboarding@resend.dev>"

    # Google Identity Services
    google_client_id: str = ""
    google_maps_api_key: str = ""

    # VerifyNow KYC. Empty key means manual review, not a live check.
    verifynow_api_key: str = ""
    verifynow_base_url: str = "https://www.verifynow.co.za/api/external"
    verifynow_mode: str = "sandbox"

    # Payments. mock is a test double and does not hold money.
    payment_provider: str = "mock"
    paystack_secret_key: str = ""
    paystack_public_key: str = ""
    tradesafe_client_id: str = ""
    tradesafe_client_secret: str = ""
    tradesafe_api_url: str = "https://api.tradesafe.co.za/graphql"
    webhook_secret: str = "mock-webhook-secret"

    # Pricing defaults (ZAR)
    independent_commission_percent: str = "15"
    business_commission_percent: str = "12"
    customer_booking_fee: str = "15"
    referral_discount_percent: str = "30"
    referral_discount_cap: str = "100"
    influencer_commission_percent: str = "5"
    referral_expire_days: int = 30

    # Laundry delivery. Amounts are ZAR.
    laundry_price_per_bag: str = "80"
    laundry_price_per_shoe_pair: str = "40"
    driver_collection_fee: str = "45"
    driver_return_fee: str = "45"
    delivery_upload_max_bytes: int = 5_000_000
    routing_api_url: str = ""
    routing_api_key: str = ""

    class Config:
        env_file = ".env"
        case_sensitive = False


settings = Settings()
