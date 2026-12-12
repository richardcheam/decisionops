"""Per-store agent API keys (scoped, hashed, revocable), their call ledger, and one-time approval links."""

from alembic import op
import sqlalchemy as sa

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_agent_keys",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("can_investigate", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("daily_investigations", sa.Integer, nullable=False, server_default="10"),
        sa.Column("calls_per_minute", sa.Integer, nullable=False, server_default="60"),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_by", sa.String(128)),
        sa.CheckConstraint("daily_investigations >= 0 AND calls_per_minute > 0"),
    )
    op.create_table(
        "commerce_agent_key_calls",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("key_id", sa.String, sa.ForeignKey("commerce_agent_keys.id"), nullable=False),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("tool", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("units", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("outcome IN ('ok', 'refused', 'deferred', 'rate_limited')"),
    )
    op.create_index("ix_agent_calls_key_time", "commerce_agent_key_calls", ["key_id", "created_at"])
    op.create_table(
        "commerce_approval_links",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("generation", sa.Integer),
        sa.Column("proposal_id", sa.String),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.Column("used_by", sa.String(128)),
        sa.CheckConstraint("kind IN ('proposal', 'draft')"),
    )


def downgrade():
    op.drop_table("commerce_approval_links")
    op.drop_index("ix_agent_calls_key_time", table_name="commerce_agent_key_calls")
    op.drop_table("commerce_agent_key_calls")
    op.drop_table("commerce_agent_keys")
