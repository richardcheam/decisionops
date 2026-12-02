"""Persist idempotent staff batch selections and their admission progress."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

TABLE = "commerce_investigation_batches"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("request_key", sa.String(130), nullable=False),
        sa.Column("selection_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("model", sa.String),
        sa.Column("entries", JSONB, nullable=False),
        sa.Column("pending_count", sa.Integer, nullable=False),
        sa.UniqueConstraint("store_id", "actor", "request_key", name="uq_batch_request"),
        sa.CheckConstraint(
            "jsonb_typeof(entries) = 'array' AND jsonb_array_length(entries) BETWEEN 1 AND 32 "
            "AND pending_count BETWEEN 0 AND jsonb_array_length(entries)",
            name="ck_batch_entries",
        ),
    )
    op.create_index(
        "ix_investigation_batches_pending",
        TABLE,
        ["store_id", "created_at", "id"],
        postgresql_where=sa.text("pending_count > 0"),
    )


def downgrade():
    op.drop_table(TABLE)
