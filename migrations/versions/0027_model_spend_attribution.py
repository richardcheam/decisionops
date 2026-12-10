"""Attribute each metered model call to the investigation step that made it."""

from alembic import op
import sqlalchemy as sa

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("commerce_public_model_budget", sa.Column("run_id", sa.String(length=64)))
    op.add_column("commerce_public_model_budget", sa.Column("step", sa.String(length=64)))
    op.add_column("commerce_public_model_budget", sa.Column("model", sa.String(length=128)))
    op.create_index(
        "ix_commerce_public_model_budget_run", "commerce_public_model_budget", ["run_id"]
    )


def downgrade():
    op.drop_index("ix_commerce_public_model_budget_run", "commerce_public_model_budget")
    op.drop_column("commerce_public_model_budget", "model")
    op.drop_column("commerce_public_model_budget", "step")
    op.drop_column("commerce_public_model_budget", "run_id")
