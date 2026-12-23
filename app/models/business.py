"""Business accounts, employees and invitations"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, JSON, Boolean, Text
from datetime import datetime

from app.db.database import Base


class Business(Base):
    __tablename__ = "businesses"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    phone = Column(String, nullable=True)
    location = Column(String, nullable=True)
    logo_url = Column(String, nullable=True)
    pictures = Column(JSON, default=list)
    instagram = Column(String, nullable=True)
    facebook = Column(String, nullable=True)
    twitter = Column(String, nullable=True)
    website = Column(String, nullable=True)
    category_ids = Column(JSON, default=list)
    packages = Column(JSON, default=list)
    working_hours = Column(JSON, default=dict)
    kyb_status = Column(String(32), default="NOT_STARTED", index=True)
    is_laundry_partner = Column(Boolean, default=False, index=True)
    laundry_latitude = Column(String, nullable=True)
    laundry_longitude = Column(String, nullable=True)
    laundry_daily_capacity = Column(Integer, default=40)
    laundry_turnaround_hours = Column(Integer, default=48)
    laundry_areas = Column(JSON, default=list)
    laundry_approved = Column(Boolean, default=False)
    laundry_prices = Column(JSON, default=dict)
    completed_jobs = Column(Integer, default=0)
    average_rating = Column(String, default="0.0")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class BusinessEmployee(Base):
    __tablename__ = "business_employees"

    id = Column(Integer, primary_key=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False, index=True)
    role_name = Column(String, default="employee")
    permissions = Column(JSON, default=list)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class EmployeeInvitation(Base):
    __tablename__ = "employee_invitations"

    id = Column(Integer, primary_key=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=False, index=True)
    email = Column(String, nullable=False, index=True)
    first_name = Column(String, nullable=False)
    last_name = Column(String, nullable=False)
    phone = Column(String, nullable=True)
    role_name = Column(String, default="employee")
    permissions = Column(JSON, default=list)
    token_hash = Column(String, unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    invited_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
