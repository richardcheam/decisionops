"""Order status, shipping address and shop-recorded compensations (M17-C2)."""

from alembic import op
import sqlalchemy as sa

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "orders", sa.Column("status", sa.String(16), nullable=False, server_default="open")
    )
    op.add_column("orders", sa.Column("shipping_address", sa.String(160)))
    op.add_column("orders", sa.Column("shipping_city", sa.String(80)))
    op.create_check_constraint("ck_order_status", "orders", "status IN ('open','cancelled')")
    op.execute(
        """
        UPDATE orders o SET shipping_address = p.delivery_address, shipping_city = p.city
        FROM (
          SELECT DISTINCT ON (order_id) order_id, delivery_address, city
          FROM commerce_delivery_parcels ORDER BY order_id, shipment_id
        ) p WHERE p.order_id = o.id
        """
    )
    op.add_column("resolutions", sa.Column("shop_ref", sa.String(80)))
    op.create_index(
        "uq_resolution_shop_ref_variant",
        "resolutions",
        ["shop_ref", "variant_id"],
        unique=True,
        postgresql_where=sa.text("shop_ref IS NOT NULL"),
    )
    op.add_column("commerce_replacement_orders", sa.Column("ship_to_address", sa.String(160)))
    op.add_column("commerce_replacement_orders", sa.Column("ship_to_city", sa.String(80)))


def downgrade():
    op.drop_column("commerce_replacement_orders", "ship_to_city")
    op.drop_column("commerce_replacement_orders", "ship_to_address")
    op.drop_index("uq_resolution_shop_ref_variant", table_name="resolutions")
    op.drop_column("resolutions", "shop_ref")
    op.drop_constraint("ck_order_status", "orders")
    op.drop_column("orders", "shipping_city")
    op.drop_column("orders", "shipping_address")
    op.drop_column("orders", "status")
