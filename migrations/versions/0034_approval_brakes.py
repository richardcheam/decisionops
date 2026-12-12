"""Ledger of automatic approvals (for the brakes) and notices to staff."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_policy_approval_ledger",
        sa.Column("review_id", sa.String, sa.ForeignKey("commerce_reviews.id"), primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("customer_key", sa.String),
        sa.Column("amount_minor", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="active"),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("amount_minor > 0 AND status IN ('active', 'undone', 'cancelled')"),
    )
    op.create_index(
        "ix_policy_ledger_store_time", "commerce_policy_approval_ledger", ["store_id", "created_at"]
    )
    op.create_table(
        "commerce_staff_notices",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("recipient", sa.String(128), nullable=False),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("details", postgresql.JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True)),
    )


def downgrade():
    op.drop_table("commerce_staff_notices")
    op.drop_index("ix_policy_ledger_store_time", table_name="commerce_policy_approval_ledger")
    op.drop_table("commerce_policy_approval_ledger")
