"""Application configuration"""
from pydantic_settings import BaseSettings
from typing import Optional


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
    app_name: str = "SIR"
    debug: bool = False
    api_version: str = "v1"

    # CORS
    allowed_origins: list[str] = [
        "http://localhost:3000",
        "http://localhost:3001",
    ]

    # Admin bootstrap. Leave password empty to skip auto-creation.
    admin_email: str = "admin@sir.local"
    admin_password: str = ""

    # Public app URL used in email links
    frontend_url: str = "http://localhost:3000"
    invitation_expire_hours: int = 168
    dispute_window_hours: int = 48

    # Email (Resend)
    resend_api_key: str = ""
    email_from: str = "SIR <onboarding@resend.dev>"

    # Google Identity Services
    google_client_id: str = ""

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

    class Config:
        env_file = ".env"
        case_sensitive = False


settings = Settings()
