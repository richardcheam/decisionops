"""Store display order numbers and the original demo seed time."""

from alembic import op
import sqlalchemy as sa

from decisionops.store.order_numbers import LEGACY_ORDER_NUMBERS


revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("orders", sa.Column("display_number", sa.String(9)))
    op.create_unique_constraint("uq_order_display_number", "orders", ["store_id", "display_number"])
    op.add_column("seed_versions", sa.Column("created_at", sa.DateTime(timezone=True)))
    orders = sa.table("orders", sa.column("id"), sa.column("store_id"), sa.column("display_number"))
    for order, number in LEGACY_ORDER_NUMBERS.items():
        op.execute(
            orders.update()
            .where(orders.c.store_id == "demo-store", orders.c.id == order)
            .values(display_number=number)
        )
    op.execute(
        """
        UPDATE seed_versions
        SET created_at = (
            SELECT dispatched_at + interval '192 hours'
            FROM commerce_delivery_parcels
            WHERE store_id = 'demo-store' AND shipment_id = 'PARCEL-LYON'
        )
        WHERE id IN ('commerce-delivery-fr-v1', 'commerce-delivery-fr-compact-v1',
                     'commerce-delivery-fr-compact-v2', 'commerce-delivery-fr-compact-v3')
        """
    )


def downgrade():
    op.drop_column("seed_versions", "created_at")
    op.drop_constraint("uq_order_display_number", "orders", type_="unique")
    op.drop_column("orders", "display_number")
