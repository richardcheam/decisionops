"""Persist scoped customer intake drafts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_customer_intakes",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column(
            "conversation_id",
            sa.String,
            sa.ForeignKey("commerce_customer_conversations.id"),
            nullable=False,
        ),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("customer_id", sa.String(128), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("message", sa.String(2000), nullable=False),
        sa.Column("state", JSONB, nullable=False),
        sa.UniqueConstraint("conversation_id", "request_id", name="uq_customer_intake_request"),
    )


def downgrade():
    op.drop_table("commerce_customer_intakes")
