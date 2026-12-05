"""Track the last verified provider outcome without storing request content."""

from alembic import op
import sqlalchemy as sa

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "commerce_public_model_budget",
        sa.Column("provider_status", sa.String(length=16)),
    )
    op.add_column(
        "commerce_public_model_budget",
        sa.Column("checked_at", sa.DateTime(timezone=True)),
    )


def downgrade():
    op.drop_column("commerce_public_model_budget", "checked_at")
    op.drop_column("commerce_public_model_budget", "provider_status")
