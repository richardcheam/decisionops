"""Store the exact amount of approved local refunds."""

from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_resolution_operation_kind", "resolutions", type_="check")
    op.create_check_constraint(
        "ck_resolution_operation_kind",
        "resolutions",
        "operation_id IS NULL OR kind IN ('replacement', 'refund')",
    )
    op.create_table(
        "commerce_refund_receipts",
        sa.Column(
            "operation_id",
            sa.String,
            sa.ForeignKey("commerce_operations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("amount_minor", sa.Integer, nullable=False),
        sa.CheckConstraint("amount_minor > 0"),
    )


def downgrade():
    op.create_check_constraint(
        "ck_legacy_resolution_operation_kind",
        "resolutions",
        "operation_id IS NULL OR kind = 'replacement'",
    )
    op.drop_table("commerce_refund_receipts")
    op.drop_constraint("ck_resolution_operation_kind", "resolutions", type_="check")
    op.execute(
        "ALTER TABLE resolutions RENAME CONSTRAINT ck_legacy_resolution_operation_kind "
        "TO ck_resolution_operation_kind"
    )
