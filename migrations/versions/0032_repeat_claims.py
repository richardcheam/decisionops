"""Repeat claimers: a dated compensation record and the policy's limit and window."""

from alembic import op
import sqlalchemy as sa

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "policy_versions",
        sa.Column("repeat_claim_limit", sa.Integer, nullable=False, server_default="2"),
    )
    op.add_column(
        "policy_versions",
        sa.Column("repeat_claim_window_days", sa.Integer, nullable=False, server_default="90"),
    )
    op.create_check_constraint(
        "ck_policy_repeat_claims",
        "policy_versions",
        "repeat_claim_limit BETWEEN 1 AND 100 AND repeat_claim_window_days BETWEEN 1 AND 3650",
    )
    op.add_column("resolutions", sa.Column("created_at", sa.DateTime(timezone=True)))
    # Existing rows are audit records and cannot be updated. Their date is read from the
    # operation that made them (commerce_operations.completed_at); history with no operation
    # stays undated and counts as recent: an unknown date never lets a claimer through.


def downgrade():
    op.drop_column("resolutions", "created_at")
    op.drop_constraint("ck_policy_repeat_claims", "policy_versions")
    op.drop_column("policy_versions", "repeat_claim_window_days")
    op.drop_column("policy_versions", "repeat_claim_limit")
