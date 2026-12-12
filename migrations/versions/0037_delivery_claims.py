"""Customer claims relayed by a helpdesk that a person must triage, as a delivery trigger."""

from alembic import op
import sqlalchemy as sa

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "commerce_delivery_claims",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column(
            "shipment_id",
            sa.String,
            sa.ForeignKey("commerce_delivery_parcels.shipment_id"),
            nullable=False,
        ),
        sa.Column("claim_type", sa.String(16), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("message", sa.String(2000), nullable=False),
        sa.Column("deadline_text", sa.String(120)),
        sa.Column("urgent", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "claim_type IN ('damaged','wrong_item','missing_item','very_late','not_received','multiple','other')"
        ),
    )
    op.create_index(
        "ix_delivery_claims_parcel", "commerce_delivery_claims", ["store_id", "shipment_id"]
    )
    op.execute(
        """
        DO $$
        DECLARE name text;
        BEGIN
          SELECT conname INTO name FROM pg_constraint
          WHERE conrelid = 'commerce_delivery_triggers'::regclass AND contype = 'c'
            AND pg_get_constraintdef(oid) LIKE '%carrier_conflict%';
          IF name IS NOT NULL THEN
            EXECUTE format('ALTER TABLE commerce_delivery_triggers DROP CONSTRAINT %I', name);
          END IF;
        END $$;
        """
    )
    op.create_check_constraint(
        "ck_delivery_trigger_kind",
        "commerce_delivery_triggers",
        "kind IN ('overdue','nonreceipt','carrier_conflict','customer_claim')",
    )


def downgrade():
    op.drop_constraint("ck_delivery_trigger_kind", "commerce_delivery_triggers")
    op.create_check_constraint(
        "commerce_delivery_triggers_kind_check",
        "commerce_delivery_triggers",
        "kind IN ('overdue','nonreceipt','carrier_conflict')",
    )
    op.drop_index("ix_delivery_claims_parcel", table_name="commerce_delivery_claims")
    op.drop_table("commerce_delivery_claims")
