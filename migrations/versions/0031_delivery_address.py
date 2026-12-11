"""The delivery address on the parcel, so code can compare it with what a photo shows."""

from alembic import op
import sqlalchemy as sa

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "commerce_delivery_parcels", sa.Column("delivery_address", sa.String(160), nullable=True)
    )


def downgrade():
    op.drop_column("commerce_delivery_parcels", "delivery_address")
