"""Store the scheduled sweep watermark and exact fictional carrier claim receipts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_delivery_sweeps",
        sa.Column("store_id", sa.String, primary_key=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "commerce_carrier_claims",
        sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("reference", sa.String, nullable=False, unique=True),
        sa.Column("draft", JSONB, nullable=False),
        sa.Column("receipt", JSONB, nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute(
        "CREATE TRIGGER commerce_immutable BEFORE UPDATE OR DELETE ON commerce_carrier_claims "
        "FOR EACH ROW EXECUTE FUNCTION commerce_reject_audit_mutation()"
    )


def downgrade():
    op.drop_table("commerce_carrier_claims")
    op.drop_table("commerce_delivery_sweeps")
