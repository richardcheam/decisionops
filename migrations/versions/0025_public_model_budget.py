"""Persist public demo model reservations in the control database."""

from alembic import op
import sqlalchemy as sa

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_public_model_budget",
        sa.Column("call_id", sa.Uuid(), primary_key=True),
        sa.Column("reserved_nanos", sa.BigInteger(), nullable=False),
        sa.Column("charged_nanos", sa.BigInteger()),
        sa.Column("settled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("reserved_nanos > 0 AND charged_nanos >= 0"),
        sa.CheckConstraint("(charged_nanos IS NULL) = (settled_at IS NULL)"),
    )
    op.create_index(
        "ix_commerce_public_model_budget_settled",
        "commerce_public_model_budget",
        ["settled_at"],
    )


def downgrade():
    op.drop_table("commerce_public_model_budget")
