"""Driver profiles, laundry orders, delivery jobs, evidence and earnings.

Revision ID: 005_driver_delivery
Revises: 004_marketplace
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "005_driver_delivery"
down_revision: Union[str, None] = "004_marketplace"
branch_labels: Union[Sequence[str], None] = None
depends_on: Union[Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("businesses", sa.Column("is_laundry_partner", sa.Boolean(), nullable=True, server_default=sa.false()))
    op.add_column("businesses", sa.Column("laundry_latitude", sa.String(), nullable=True))
    op.add_column("businesses", sa.Column("laundry_longitude", sa.String(), nullable=True))
    op.create_table(
        "driver_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("is_available", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("verification_status", sa.String(length=32), nullable=True),
        sa.Column("service_areas", sa.JSON(), nullable=True),
        sa.Column("vehicle_type", sa.String(), nullable=True),
        sa.Column("vehicle_make", sa.String(), nullable=True),
        sa.Column("vehicle_registration", sa.String(), nullable=True),
        sa.Column("completed_jobs", sa.Integer(), nullable=True),
        sa.Column("average_rating", sa.String(), nullable=True),
        sa.Column("total_ratings", sa.Integer(), nullable=True),
        sa.Column("onboarding_complete", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "laundry_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("laundromat_id", sa.Integer(), sa.ForeignKey("businesses.id"), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=True),
        sa.Column("collection_address", sa.String(), nullable=False),
        sa.Column("collection_latitude", sa.String(), nullable=True),
        sa.Column("collection_longitude", sa.String(), nullable=True),
        sa.Column("laundromat_address", sa.String(), nullable=False),
        sa.Column("laundromat_latitude", sa.String(), nullable=True),
        sa.Column("laundromat_longitude", sa.String(), nullable=True),
        sa.Column("bag_count", sa.Integer(), nullable=True),
        sa.Column("shoe_pair_count", sa.Integer(), nullable=True),
        sa.Column("item_notes", sa.Text(), nullable=True),
        sa.Column("special_instructions", sa.Text(), nullable=True),
        sa.Column("requested_collection_at", sa.DateTime(), nullable=False),
        sa.Column("agreed_price", sa.String(), nullable=False),
        sa.Column("collection_driver_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("collection_job_id", sa.Integer(), nullable=True),
        sa.Column("return_job_id", sa.Integer(), nullable=True),
        sa.Column("dispute_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "delivery_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("laundry_orders.id"), nullable=False),
        sa.Column("leg", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=True),
        sa.Column("driver_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("collection_address", sa.String(), nullable=False),
        sa.Column("dropoff_address", sa.String(), nullable=False),
        sa.Column("collection_latitude", sa.String(), nullable=True),
        sa.Column("collection_longitude", sa.String(), nullable=True),
        sa.Column("dropoff_latitude", sa.String(), nullable=True),
        sa.Column("dropoff_longitude", sa.String(), nullable=True),
        sa.Column("estimated_distance_km", sa.String(), nullable=True),
        sa.Column("estimated_duration_min", sa.Integer(), nullable=True),
        sa.Column("estimated_earnings", sa.String(), nullable=False),
        sa.Column("required_at", sa.DateTime(), nullable=False),
        sa.Column("bag_count", sa.Integer(), nullable=True),
        sa.Column("shoe_pair_count", sa.Integer(), nullable=True),
        sa.Column("issue_reason", sa.Text(), nullable=True),
        sa.Column("assigned_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("order_id", "leg", name="uq_delivery_job_order_leg"),
    )
    op.create_table(
        "job_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("delivery_jobs.id"), nullable=False),
        sa.Column("driver_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "job_status_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("delivery_jobs.id"), nullable=False),
        sa.Column("previous_status", sa.String(length=40), nullable=False),
        sa.Column("new_status", sa.String(length=40), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("actor_role", sa.String(length=16), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "delivery_evidence",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("delivery_jobs.id"), nullable=False),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("laundry_orders.id"), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("driver_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("bag_count", sa.Integer(), nullable=True),
        sa.Column("shoe_pair_count", sa.Integer(), nullable=True),
        sa.Column("photo_path", sa.String(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "driver_earnings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("driver_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("delivery_jobs.id"), nullable=False, unique=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("laundry_orders.id"), nullable=False),
        sa.Column("amount", sa.String(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=True),
        sa.Column("adjustment_reason", sa.Text(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("paid_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("driver_earnings")
    op.drop_table("delivery_evidence")
    op.drop_table("job_status_history")
    op.drop_table("job_assignments")
    op.drop_table("delivery_jobs")
    op.drop_table("laundry_orders")
    op.drop_table("driver_profiles")
    op.drop_column("businesses", "laundry_longitude")
    op.drop_column("businesses", "laundry_latitude")
    op.drop_column("businesses", "is_laundry_partner")
