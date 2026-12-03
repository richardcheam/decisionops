"""Persist authenticated verification of scoped item complaints."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_verified_resolution_claims",
        sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), primary_key=True),
        sa.Column("revision", sa.String, nullable=False),
        sa.Column("claim_type", sa.String, nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("request", JSONB, nullable=False),
        sa.Column("photo_reference", sa.String(128)),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("claim_type IN ('damaged', 'wrong_item', 'missing_item')"),
        sa.CheckConstraint("claim_type <> 'damaged' OR photo_reference IS NOT NULL"),
    )


def downgrade():
    op.drop_table("commerce_verified_resolution_claims")
