"""Record approved vouchers and scheduled carrier rechecks."""

from alembic import op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_resolution_followups",
        sa.Column(
            "operation_id",
            sa.String,
            sa.ForeignKey("commerce_operations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("action", sa.String, nullable=False),
        sa.Column("voucher_code", sa.String, unique=True),
        sa.Column("amount_minor", sa.Integer),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "(action = 'voucher' AND voucher_code IS NOT NULL AND amount_minor IS NOT NULL "
            "AND amount_minor > 0 AND due_at IS NULL AND checked_at IS NULL) OR "
            "(action = 'wait_and_recheck' AND voucher_code IS NULL AND amount_minor IS NULL "
            "AND due_at IS NOT NULL)"
        ),
    )


def downgrade():
    op.drop_table("commerce_resolution_followups")
