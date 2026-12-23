"""User model - base for Customer and Provider"""
from sqlalchemy import Column, Integer, String, DateTime, Enum, Boolean, JSON
from datetime import datetime
import enum

from app.db.database import Base


class UserRole(str, enum.Enum):
    """User role enumeration"""
    CUSTOMER = "CUSTOMER"
    PROVIDER = "PROVIDER"
    BUSINESS = "BUSINESS"
    EMPLOYEE = "EMPLOYEE"
    DRIVER = "DRIVER"
    ADMIN = "ADMIN"


class User(Base):
    """Base user model shared by customers, providers, businesses and employees"""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    phone = Column(String, nullable=False, default="")
    first_name = Column(String, nullable=False)
    last_name = Column(String, nullable=False)
    password_hash = Column(String, nullable=False)
    role = Column(Enum(UserRole), nullable=False)
    # Extra roles on the same identity, e.g. a customer who is also a provider.
    extra_roles = Column(JSON, default=list)
    is_active = Column(Boolean, default=True)
    is_suspended = Column(Boolean, default=False)
    email_verified = Column(Boolean, default=False)
    google_sub = Column(String, unique=True, nullable=True)
    deletion_requested_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def has_role(self, role: str) -> bool:
        wanted = role.upper()
        if self.role and self.role.value == wanted:
            return True
        return wanted in (self.extra_roles or [])

    def __repr__(self):
        return f"<User {self.email} ({self.role})>"
