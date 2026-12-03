"""Audit versioned approval policy settings and proposal decisions."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_approval_policy_versions",
        sa.Column("store_id", sa.String, primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("mode", sa.String, nullable=False),
        sa.Column("rules", JSONB, nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("activation", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version > 0 AND mode IN ('off', 'shadow', 'on')"),
    )
    op.create_table(
        "commerce_approval_policy_observations",
        sa.Column("proposal_id", sa.String, sa.ForeignKey("commerce_proposals.id"), nullable=True),
        sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("generation", sa.Integer, primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("decision", sa.String, nullable=False),
        sa.Column("reason", sa.String, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["store_id", "version"],
            [
                "commerce_approval_policy_versions.store_id",
                "commerce_approval_policy_versions.version",
            ],
        ),
        sa.CheckConstraint("decision IN ('manual', 'would_approve', 'approve')"),
    )

    op.create_table(
        "commerce_policy_confirmations",
        sa.Column("review_id", sa.String, sa.ForeignKey("commerce_reviews.id"), primary_key=True),
        sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.ForeignKeyConstraint(
            ["store_id", "version"],
            [
                "commerce_approval_policy_versions.store_id",
                "commerce_approval_policy_versions.version",
            ],
        ),
        sa.CheckConstraint("status IN ('pending', 'confirmed', 'cancelled')"),
    )
    for table in ("commerce_approval_policy_versions", "commerce_approval_policy_observations"):
        op.execute(
            f"CREATE TRIGGER commerce_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION commerce_reject_audit_mutation()"
        )


def downgrade():
    op.drop_table("commerce_policy_confirmations")
    op.drop_table("commerce_approval_policy_observations")
    op.drop_table("commerce_approval_policy_versions")
