"""Persist case-scoped visual evidence and model-read findings."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_visual_evidence",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
        sa.Column("generation", sa.Integer, nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("preview", sa.LargeBinary, nullable=False),
        sa.Column("result", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('slip', 'damage')"),
        sa.CheckConstraint("octet_length(preview) BETWEEN 24 AND 2000000"),
    )

    op.execute(
        "CREATE TRIGGER commerce_immutable BEFORE UPDATE OR DELETE ON commerce_visual_evidence "
        "FOR EACH ROW EXECUTE FUNCTION commerce_reject_audit_mutation()"
    )


def downgrade():
    op.drop_table("commerce_visual_evidence")
