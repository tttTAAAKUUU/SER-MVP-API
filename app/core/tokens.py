"""Opaque token helpers. Only the hash is stored."""
import hashlib
import secrets
from datetime import datetime, timedelta


def new_secret() -> tuple[str, str]:
    raw = secrets.token_urlsafe(32)
    return raw, hashlib.sha256(raw.encode()).hexdigest()


def hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def expiry(hours: int = 24) -> datetime:
    return datetime.utcnow() + timedelta(hours=hours)
