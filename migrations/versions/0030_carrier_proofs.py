"""Fictional carrier proofs of delivery: photo, signature and location, per shipment."""

from alembic import op
import sqlalchemy as sa

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_carrier_proofs",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column(
            "shipment_id",
            sa.String,
            sa.ForeignKey("commerce_delivery_parcels.shipment_id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("photo", sa.LargeBinary),
        sa.Column("signature", sa.LargeBinary),
        sa.Column("latitude", sa.Float),
        sa.Column("longitude", sa.Float),
        sa.Column("location_label", sa.String(160)),
        sa.CheckConstraint(
            "(latitude IS NULL) = (longitude IS NULL) AND "
            "(latitude IS NULL OR (latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180))",
            name="ck_carrier_proof_location",
        ),
    )


def downgrade():
    op.drop_table("commerce_carrier_proofs")
