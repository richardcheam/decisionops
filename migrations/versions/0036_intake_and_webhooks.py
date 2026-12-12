"""Signed intake keys, per-store integration settings, intake idempotency and the webhook outbox."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_intake_keys",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_by", sa.String(128)),
    )
    op.create_table(
        "commerce_store_integrations",
        sa.Column("store_id", sa.String, primary_key=True),
        sa.Column("webhook_url", sa.String(500)),
        sa.Column("webhook_since", sa.DateTime(timezone=True)),
        sa.Column("auto_investigate", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("auto_daily_cap", sa.Integer, nullable=False, server_default="10"),
        sa.Column("updated_by", sa.String(128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("auto_daily_cap >= 0"),
    )
    op.create_table(
        "commerce_intake_events",
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("event_id", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("key_id", sa.String, nullable=False),
        sa.Column("body_hash", sa.String(64), nullable=False),
        sa.Column("result", postgresql.JSONB, nullable=False),
        sa.Column("auto_investigated", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("store_id", "event_id"),
    )
    op.create_table(
        "commerce_webhook_outbox",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("event", sa.String(40), nullable=False),
        sa.Column("dedupe_key", sa.String(200), nullable=False),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.String(300)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("store_id", "event", "dedupe_key"),
        sa.CheckConstraint("status IN ('pending', 'delivered', 'failed')"),
    )
    op.create_index(
        "ix_webhook_outbox_due", "commerce_webhook_outbox", ["status", "next_attempt_at"]
    )


def downgrade():
    op.drop_index("ix_webhook_outbox_due", table_name="commerce_webhook_outbox")
    op.drop_table("commerce_webhook_outbox")
    op.drop_table("commerce_intake_events")
    op.drop_table("commerce_store_integrations")
    op.drop_table("commerce_intake_keys")
