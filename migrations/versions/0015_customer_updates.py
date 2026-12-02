"""Store immutable staff replies and customer-scoped in-app updates."""

from alembic import op
import sqlalchemy as sa


revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def customer_links():
    return (
        sa.ForeignKeyConstraint(
            ["case_id", "order_id"], ["commerce_cases.id", "commerce_cases.order_id"]
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "store_id"], ["commerce_customers.id", "commerce_customers.store_id"]
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "order_id"],
            ["commerce_customer_orders.customer_id", "commerce_customer_orders.order_id"],
        ),
    )


def upgrade():
    op.create_table(
        "commerce_case_messages",
        sa.Column("id", sa.String, primary_key=True),
        sa.Column("case_id", sa.String, nullable=False),
        sa.Column("order_id", sa.String, nullable=False),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("customer_id", sa.String(128), nullable=False),
        sa.Column("conversation_id", sa.String, nullable=False),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("author", sa.String(128), nullable=False),
        sa.Column("text", sa.String(1000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("case_id", "request_id", name="uq_case_message_request"),
        sa.ForeignKeyConstraint(
            ["conversation_id", "customer_id"],
            ["commerce_customer_conversations.id", "commerce_customer_conversations.customer_id"],
        ),
        *customer_links(),
    )
    op.create_index(
        "ix_case_messages_account",
        "commerce_case_messages",
        ["store_id", "customer_id", "created_at"],
    )
    op.execute(
        """
        CREATE TRIGGER commerce_immutable BEFORE UPDATE OR DELETE
        ON commerce_case_messages FOR EACH ROW EXECUTE FUNCTION commerce_reject_audit_mutation()
        """
    )
    op.create_table(
        "commerce_customer_notifications",
        sa.Column("id", sa.String, sa.ForeignKey("commerce_case_events.id"), primary_key=True),
        sa.Column("case_id", sa.String, nullable=False),
        sa.Column("order_id", sa.String, nullable=False),
        sa.Column("store_id", sa.String, nullable=False),
        sa.Column("customer_id", sa.String(128), nullable=False),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("body", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('message', 'status')"),
        *customer_links(),
    )
    op.create_index(
        "ix_customer_notifications_account",
        "commerce_customer_notifications",
        ["store_id", "customer_id", "created_at"],
    )


def downgrade():
    op.drop_table("commerce_customer_notifications")
    op.drop_table("commerce_case_messages")
