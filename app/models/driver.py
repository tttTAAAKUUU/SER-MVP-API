"""Driver profiles, laundry orders, delivery jobs, evidence and earnings."""
from datetime import datetime
import enum

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint

from app.db.database import Base


class DriverVerification(str, enum.Enum):
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    SUSPENDED = "SUSPENDED"


class LaundryOrderStatus(str, enum.Enum):
    REQUESTED = "REQUESTED"
    AWAITING_QUOTE = "AWAITING_QUOTE"
    ACCEPTED = "ACCEPTED"
    COLLECTING = "COLLECTING"
    DROPPED_OFF = "DROPPED_OFF"
    AT_LAUNDROMAT = "AT_LAUNDROMAT"
    CLEANING = "CLEANING"
    READY_FOR_RETURN = "READY_FOR_RETURN"
    RETURNING = "RETURNING"
    DELIVERED = "DELIVERED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    ISSUE = "ISSUE"
    DISPUTED = "DISPUTED"
    FAILED_DELIVERY = "FAILED_DELIVERY"


class JobLeg(str, enum.Enum):
    COLLECTION = "COLLECTION"
    RETURN = "RETURN"


class JobStatus(str, enum.Enum):
    OPEN = "OPEN"
    DRIVER_ASSIGNED = "DRIVER_ASSIGNED"
    EN_ROUTE_TO_COLLECTION = "EN_ROUTE_TO_COLLECTION"
    ARRIVED_AT_COLLECTION = "ARRIVED_AT_COLLECTION"
    COLLECTION_CONFIRMED = "COLLECTION_CONFIRMED"
    IN_TRANSIT_TO_LAUNDROMAT = "IN_TRANSIT_TO_LAUNDROMAT"
    LAUNDROMAT_DROPOFF_CONFIRMED = "LAUNDROMAT_DROPOFF_CONFIRMED"
    READY_FOR_RETURN = "READY_FOR_RETURN"
    RETURN_DRIVER_ASSIGNED = "RETURN_DRIVER_ASSIGNED"
    EN_ROUTE_TO_LAUNDROMAT = "EN_ROUTE_TO_LAUNDROMAT"
    ARRIVED_AT_LAUNDROMAT = "ARRIVED_AT_LAUNDROMAT"
    RETURN_COLLECTION_CONFIRMED = "RETURN_COLLECTION_CONFIRMED"
    EN_ROUTE_TO_CUSTOMER = "EN_ROUTE_TO_CUSTOMER"
    CUSTOMER_DELIVERY_CONFIRMED = "CUSTOMER_DELIVERY_CONFIRMED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    ISSUE = "ISSUE"
    NEEDS_REASSIGNMENT = "NEEDS_REASSIGNMENT"


class EarningStatus(str, enum.Enum):
    ESTIMATED = "ESTIMATED"
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    PAID = "PAID"
    ADJUSTED = "ADJUSTED"


class DriverProfile(Base):
    __tablename__ = "driver_profiles"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False, index=True)
    is_available = Column(Boolean, default=False, nullable=False)
    verification_status = Column(String(32), default=DriverVerification.PENDING.value, index=True)
    service_areas = Column(JSON, default=list)
    vehicle_type = Column(String, nullable=True)
    vehicle_make = Column(String, nullable=True)
    vehicle_registration = Column(String, nullable=True)
    completed_jobs = Column(Integer, default=0)
    average_rating = Column(String, default="0.0")
    total_ratings = Column(Integer, default=0)
    onboarding_complete = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class LaundryOrder(Base):
    __tablename__ = "laundry_orders"

    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    laundromat_id = Column(Integer, ForeignKey("businesses.id"), nullable=False, index=True)
    status = Column(String(32), default=LaundryOrderStatus.REQUESTED.value, index=True)
    collection_address = Column(String, nullable=False)
    collection_latitude = Column(String, nullable=True)
    collection_longitude = Column(String, nullable=True)
    laundromat_address = Column(String, nullable=False)
    laundromat_latitude = Column(String, nullable=True)
    laundromat_longitude = Column(String, nullable=True)
    bag_count = Column(Integer, default=1)
    shoe_pair_count = Column(Integer, default=0)
    bags = Column(JSON, default=list)
    shoes = Column(JSON, default=list)
    addons = Column(JSON, default=dict)
    price_breakdown = Column(JSON, default=dict)
    turnaround_hours = Column(Integer, default=48)
    item_notes = Column(Text, nullable=True)
    special_instructions = Column(Text, nullable=True)
    requested_collection_at = Column(DateTime, nullable=False)
    agreed_price = Column(String, nullable=False)
    revised_quote = Column(String, nullable=True)
    quote_status = Column(String(32), nullable=True)
    requires_quote = Column(Boolean, default=False)
    collection_driver_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    collection_job_id = Column(Integer, nullable=True)
    return_job_id = Column(Integer, nullable=True)
    dispute_reason = Column(Text, nullable=True)
    customer_rating = Column(Integer, nullable=True)
    customer_confirmed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class DeliveryJob(Base):
    __tablename__ = "delivery_jobs"
    __table_args__ = (UniqueConstraint("order_id", "leg", name="uq_delivery_job_order_leg"),)

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("laundry_orders.id"), nullable=False, index=True)
    leg = Column(String(16), nullable=False, index=True)
    status = Column(String(40), default=JobStatus.OPEN.value, index=True)
    driver_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    collection_address = Column(String, nullable=False)
    dropoff_address = Column(String, nullable=False)
    collection_latitude = Column(String, nullable=True)
    collection_longitude = Column(String, nullable=True)
    dropoff_latitude = Column(String, nullable=True)
    dropoff_longitude = Column(String, nullable=True)
    estimated_distance_km = Column(String, nullable=True)
    estimated_duration_min = Column(Integer, nullable=True)
    estimated_earnings = Column(String, nullable=False)
    required_at = Column(DateTime, nullable=False)
    bag_count = Column(Integer, nullable=True)
    shoe_pair_count = Column(Integer, nullable=True)
    issue_reason = Column(Text, nullable=True)
    assigned_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class JobAssignment(Base):
    __tablename__ = "job_assignments"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("delivery_jobs.id"), nullable=False, index=True)
    driver_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    action = Column(String(32), nullable=False)
    reason = Column(Text, nullable=True)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class JobStatusHistory(Base):
    __tablename__ = "job_status_history"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("delivery_jobs.id"), nullable=False, index=True)
    previous_status = Column(String(40), nullable=False)
    new_status = Column(String(40), nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    actor_role = Column(String(16), nullable=False)
    message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class DeliveryEvidence(Base):
    __tablename__ = "delivery_evidence"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("delivery_jobs.id"), nullable=False, index=True)
    order_id = Column(Integer, ForeignKey("laundry_orders.id"), nullable=False, index=True)
    kind = Column(String(32), nullable=False)
    driver_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    bag_count = Column(Integer, nullable=True)
    shoe_pair_count = Column(Integer, nullable=True)
    photo_path = Column(String, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class DriverEarning(Base):
    __tablename__ = "driver_earnings"

    id = Column(Integer, primary_key=True, index=True)
    driver_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("delivery_jobs.id"), nullable=False, unique=True, index=True)
    order_id = Column(Integer, ForeignKey("laundry_orders.id"), nullable=False, index=True)
    amount = Column(String, nullable=False)
    status = Column(String(16), default=EarningStatus.ESTIMATED.value, index=True)
    adjustment_reason = Column(Text, nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    paid_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
