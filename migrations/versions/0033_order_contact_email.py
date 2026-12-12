"""The contact email on an order, so a guest's history can be matched without an account."""

from alembic import op
import sqlalchemy as sa

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("orders", sa.Column("contact_email", sa.String(254), nullable=True))


def downgrade():
    op.drop_column("orders", "contact_email")
