"""Fictional store records, immutable audit, cases and local replacement ledger."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

metadata = sa.MetaData()

policies = sa.Table(
    "policy_versions",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("allow_confirmed_loss", sa.Boolean, nullable=False),
    sa.Column("max_units", sa.Integer, nullable=False),
    sa.Column("carrier_max_age_seconds", sa.Integer, nullable=False),
    sa.Column("repeat_claim_limit", sa.Integer, nullable=False, server_default="2"),
    sa.Column("repeat_claim_window_days", sa.Integer, nullable=False, server_default="90"),
    sa.UniqueConstraint("store_id", "id"),
    sa.UniqueConstraint("store_id", "version"),
    sa.CheckConstraint(
        "version > 0 AND max_units BETWEEN 1 AND 1000 AND carrier_max_age_seconds > 0"
    ),
    sa.CheckConstraint(
        "repeat_claim_limit BETWEEN 1 AND 100 AND repeat_claim_window_days BETWEEN 1 AND 3650",
        name="ck_policy_repeat_claims",
    ),
)
orders = sa.Table(
    "orders",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("policy_id", sa.String, nullable=False),
    sa.Column("currency", sa.String(3), nullable=False),
    sa.Column("resolution_history_complete", sa.Boolean, nullable=False),
    sa.Column("compensation_revision", sa.BigInteger, nullable=False, server_default="0"),
    sa.Column("display_number", sa.String(9)),
    sa.Column("contact_email", sa.String(254)),
    sa.Column("status", sa.String(16), nullable=False, server_default="open"),
    sa.Column("shipping_address", sa.String(160)),
    sa.Column("shipping_city", sa.String(80)),
    sa.UniqueConstraint("store_id", "display_number", name="uq_order_display_number"),
    sa.CheckConstraint("status IN ('open','cancelled')", name="ck_order_status"),
    sa.CheckConstraint("compensation_revision >= 0", name="ck_compensation_revision"),
    sa.ForeignKeyConstraint(
        ["store_id", "policy_id"], ["policy_versions.store_id", "policy_versions.id"]
    ),
    sa.CheckConstraint("currency ~ '^[A-Z]{3}$'"),
)
order_lines = sa.Table(
    "order_lines",
    metadata,
    sa.Column("order_id", sa.String, sa.ForeignKey("orders.id"), primary_key=True),
    sa.Column("variant_id", sa.String, primary_key=True),
    sa.Column("quantity", sa.Integer, nullable=False),
    sa.Column("unit_price_minor", sa.BigInteger, nullable=False),
    sa.CheckConstraint("quantity BETWEEN 1 AND 1000 AND unit_price_minor >= 0"),
)
payments = sa.Table(
    "payments",
    metadata,
    sa.Column("order_id", sa.String, sa.ForeignKey("orders.id"), primary_key=True),
    sa.Column("status", sa.String, nullable=False),
    sa.Column("amount_minor", sa.BigInteger, nullable=False),
    sa.Column("currency", sa.String(3), nullable=False),
    sa.CheckConstraint("status IN ('paid', 'pending', 'failed') AND amount_minor >= 0"),
    sa.CheckConstraint("currency ~ '^[A-Z]{3}$'"),
)
shipments = sa.Table(
    "shipments",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("order_id", sa.String, sa.ForeignKey("orders.id"), nullable=False),
    sa.Column("fulfilment_status", sa.String, nullable=False),
    sa.Column("carrier_status", sa.String, nullable=False),
    sa.Column("carrier_observed_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("id", "order_id"),
    sa.CheckConstraint("fulfilment_status IN ('shipped', 'prepared')"),
    sa.CheckConstraint("carrier_status IN ('lost', 'in_transit', 'delivered', 'unknown')"),
)
shipment_lines = sa.Table(
    "shipment_lines",
    metadata,
    sa.Column("shipment_id", sa.String, primary_key=True),
    sa.Column("order_id", sa.String, nullable=False),
    sa.Column("variant_id", sa.String, primary_key=True),
    sa.Column("quantity", sa.Integer, nullable=False),
    sa.ForeignKeyConstraint(["shipment_id", "order_id"], ["shipments.id", "shipments.order_id"]),
    sa.ForeignKeyConstraint(
        ["order_id", "variant_id"], ["order_lines.order_id", "order_lines.variant_id"]
    ),
    sa.CheckConstraint("quantity BETWEEN 1 AND 1000"),
)
inventory = sa.Table(
    "inventory",
    metadata,
    sa.Column("store_id", sa.String, primary_key=True),
    sa.Column("variant_id", sa.String, primary_key=True),
    sa.Column("on_hand", sa.Integer, nullable=False),
    sa.Column("reserved", sa.Integer, nullable=False),
    sa.CheckConstraint("on_hand >= 0 AND reserved >= 0 AND reserved <= on_hand"),
)
resolutions = sa.Table(
    "resolutions",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("order_id", sa.String, nullable=False),
    sa.Column("variant_id", sa.String, nullable=False),
    sa.Column("quantity", sa.Integer, nullable=False),
    sa.Column("kind", sa.String, nullable=False),
    sa.Column(
        "operation_id",
        sa.String,
        sa.ForeignKey("commerce_operations.id", use_alter=True, name="fk_resolution_operation"),
    ),
    sa.Column("created_at", sa.DateTime(timezone=True)),
    # The shop's own id for a compensation made at the shop (for example in its back office).
    sa.Column("shop_ref", sa.String(80)),
    sa.UniqueConstraint("operation_id", "variant_id", name="uq_resolution_operation_variant"),
    sa.Index(
        "uq_resolution_shop_ref_variant",
        "shop_ref",
        "variant_id",
        unique=True,
        postgresql_where=sa.text("shop_ref IS NOT NULL"),
    ),
    sa.CheckConstraint(
        "operation_id IS NULL OR kind IN ('replacement', 'refund')",
        name="ck_resolution_operation_kind",
    ),
    sa.ForeignKeyConstraint(
        ["order_id", "variant_id"], ["order_lines.order_id", "order_lines.variant_id"]
    ),
    sa.CheckConstraint("quantity BETWEEN 1 AND 1000 AND kind IN ('refund', 'replacement')"),
)
seed_versions = sa.Table(
    "seed_versions",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("created_at", sa.DateTime(timezone=True)),
)

# Audit snapshots are append-only; migration 0002 installs mutation guards.
investigations = sa.Table(
    "commerce_investigations",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("order_id", sa.String, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("assessment", JSONB, nullable=False),
    sa.CheckConstraint("jsonb_typeof(assessment) = 'object'"),
)
proposals = sa.Table(
    "commerce_proposals",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column(
        "investigation_id",
        sa.String,
        sa.ForeignKey("commerce_investigations.id"),
        nullable=False,
        unique=True,
    ),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("document", JSONB, nullable=False),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.CheckConstraint("jsonb_typeof(document) = 'object' AND content_hash ~ '^[0-9a-f]{64}$'"),
)

cases = sa.Table(
    "commerce_cases",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("order_id", sa.String, sa.ForeignKey("orders.id"), nullable=False),
    sa.Column("request", JSONB, nullable=False),
    sa.Column("status", sa.String, nullable=False),
    sa.Column("generation", sa.Integer, nullable=False),
    sa.Column("case_revision", sa.BigInteger, nullable=False, server_default="0"),
    sa.Column("investigation_id", sa.String, sa.ForeignKey("commerce_investigations.id")),
    sa.Column("proposal_id", sa.String, sa.ForeignKey("commerce_proposals.id")),
    sa.Column(
        "approval_id",
        sa.String,
        sa.ForeignKey("commerce_reviews.id", use_alter=True, name="fk_case_approval"),
    ),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("id", "order_id"),
    sa.CheckConstraint(
        "generation >= 0 AND status IN ('open','awaiting_review','needs_review','blocked','approved','rejected','escalated','executed')"
    ),
    sa.CheckConstraint("status NOT IN ('awaiting_review','approved') OR proposal_id IS NOT NULL"),
    sa.CheckConstraint("status != 'approved' OR approval_id IS NOT NULL"),
)
reviews = sa.Table(
    "commerce_reviews",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
    sa.Column("generation", sa.Integer, nullable=False),
    sa.Column("proposal_id", sa.String, sa.ForeignKey("commerce_proposals.id"), nullable=False),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.Column("decision", sa.String, nullable=False),
    sa.Column("actor", sa.String(128), nullable=False),
    sa.Column("operation_id", sa.String, unique=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("case_id", "generation"),
    sa.UniqueConstraint("id", "case_id"),
    sa.UniqueConstraint("id", "operation_id"),
    sa.CheckConstraint(
        "generation > 0 AND decision IN ('approve','reject') AND content_hash ~ '^[0-9a-f]{64}$'"
    ),
    sa.CheckConstraint(
        "(decision = 'approve' AND operation_id IS NOT NULL) OR (decision = 'reject' AND operation_id IS NULL)"
    ),
)
case_events = sa.Table(
    "commerce_case_events",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("sequence", sa.BigInteger, sa.Identity(), nullable=False, unique=True),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
    sa.Column("kind", sa.String, nullable=False),
    sa.Column("details", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)
operations = sa.Table(
    "commerce_operations",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("review_id", sa.String, nullable=False, unique=True),
    sa.Column("case_id", sa.String, nullable=False, unique=True),
    sa.Column("order_id", sa.String, nullable=False, unique=True),
    sa.Column("request", JSONB, nullable=False),
    sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("id", "order_id"),
    sa.ForeignKeyConstraint(
        ["review_id", "case_id"], ["commerce_reviews.id", "commerce_reviews.case_id"]
    ),
    sa.ForeignKeyConstraint(
        ["review_id", "id"], ["commerce_reviews.id", "commerce_reviews.operation_id"]
    ),
    sa.ForeignKeyConstraint(
        ["case_id", "order_id"], ["commerce_cases.id", "commerce_cases.order_id"]
    ),
)
visual_evidence = sa.Table(
    "commerce_visual_evidence",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
    sa.Column("generation", sa.Integer, nullable=False),
    sa.Column("actor", sa.String(128), nullable=False),
    sa.Column("kind", sa.String, nullable=False),
    sa.Column("preview", sa.LargeBinary, nullable=False),
    sa.Column("result", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("source", sa.String(32)),
    sa.Column("image_id", sa.String, sa.ForeignKey("commerce_evidence_images.id")),
    sa.UniqueConstraint("image_id", name="uq_visual_evidence_image"),
    sa.CheckConstraint(
        "kind IN ('slip', 'damage', 'wrong_item', 'label', 'proof_of_delivery', 'signature')"
    ),
    sa.CheckConstraint("octet_length(preview) BETWEEN 24 AND 2000000"),
)
evidence_images = sa.Table(
    "commerce_evidence_images",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("report_ref", sa.String(128), nullable=False),
    sa.Column("customer_id", sa.String(128)),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id")),
    sa.Column("source", sa.String(32), nullable=False),
    sa.Column("kind", sa.String(32), nullable=False),
    sa.Column("sha256", sa.String(64), nullable=False),
    sa.Column("content", sa.LargeBinary, nullable=False),
    sa.Column("media_type", sa.String(32), nullable=False),
    sa.Column("width", sa.Integer, nullable=False),
    sa.Column("height", sa.Integer, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("store_id", "report_ref", "sha256", name="uq_evidence_image_once"),
    sa.Index("ix_evidence_images_case", "case_id"),
)
verified_resolution_claims = sa.Table(
    "commerce_verified_resolution_claims",
    metadata,
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), primary_key=True),
    sa.Column("revision", sa.String, nullable=False),
    sa.Column("claim_type", sa.String, nullable=False),
    sa.Column("actor", sa.String(128), nullable=False),
    sa.Column("request", JSONB, nullable=False),
    sa.Column("photo_reference", sa.String(128)),
    sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("claim_type IN ('damaged', 'wrong_item', 'missing_item')"),
    sa.CheckConstraint("claim_type <> 'damaged' OR photo_reference IS NOT NULL"),
)
approval_policy_versions = sa.Table(
    "commerce_approval_policy_versions",
    metadata,
    sa.Column("store_id", sa.String, primary_key=True),
    sa.Column("version", sa.Integer, primary_key=True),
    sa.Column("mode", sa.String, nullable=False),
    sa.Column("rules", JSONB, nullable=False),
    sa.Column("actor", sa.String(128), nullable=False),
    sa.Column("activation", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("version > 0 AND mode IN ('off', 'shadow', 'on')"),
)
approval_policy_observations = sa.Table(
    "commerce_approval_policy_observations",
    metadata,
    sa.Column("proposal_id", sa.String, sa.ForeignKey("commerce_proposals.id"), nullable=True),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("generation", sa.Integer, primary_key=True),
    sa.Column("version", sa.Integer, primary_key=True),
    sa.Column("decision", sa.String, nullable=False),
    sa.Column("reason", sa.String, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["store_id", "version"],
        ["commerce_approval_policy_versions.store_id", "commerce_approval_policy_versions.version"],
    ),
    sa.CheckConstraint("decision IN ('manual', 'would_approve', 'approve')"),
)
policy_approval_ledger = sa.Table(
    "commerce_policy_approval_ledger",
    metadata,
    sa.Column("review_id", sa.String, sa.ForeignKey("commerce_reviews.id"), primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("customer_key", sa.String),
    sa.Column("amount_minor", sa.Integer, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("status", sa.String, nullable=False, server_default="active"),
    sa.Column("closed_at", sa.DateTime(timezone=True)),
    sa.CheckConstraint("amount_minor > 0 AND status IN ('active', 'undone', 'cancelled')"),
    sa.Index("ix_policy_ledger_store_time", "store_id", "created_at"),
)
staff_notices = sa.Table(
    "commerce_staff_notices",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("recipient", sa.String(128), nullable=False),
    sa.Column("kind", sa.String, nullable=False),
    sa.Column("details", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("seen_at", sa.DateTime(timezone=True)),
)
agent_keys = sa.Table(
    "commerce_agent_keys",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("label", sa.String(80), nullable=False),
    sa.Column("key_hash", sa.String(64), nullable=False, unique=True),
    sa.Column("can_investigate", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("daily_investigations", sa.Integer, nullable=False, server_default="10"),
    sa.Column("calls_per_minute", sa.Integer, nullable=False, server_default="60"),
    sa.Column("created_by", sa.String(128), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    sa.Column("revoked_by", sa.String(128)),
)
agent_key_calls = sa.Table(
    "commerce_agent_key_calls",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("key_id", sa.String, sa.ForeignKey("commerce_agent_keys.id"), nullable=False),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("tool", sa.String(64), nullable=False),
    sa.Column("outcome", sa.String(32), nullable=False),
    sa.Column("units", sa.Integer, nullable=False, server_default="0"),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_agent_calls_key_time", "key_id", "created_at"),
)
approval_links = sa.Table(
    "commerce_approval_links",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
    sa.Column("kind", sa.String(16), nullable=False),
    sa.Column("generation", sa.Integer),
    sa.Column("proposal_id", sa.String),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.Column("created_by", sa.String(128), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("used_at", sa.DateTime(timezone=True)),
    sa.Column("used_by", sa.String(128)),
)
intake_keys = sa.Table(
    "commerce_intake_keys",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("label", sa.String(80), nullable=False),
    sa.Column("created_by", sa.String(128), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    sa.Column("revoked_by", sa.String(128)),
)
store_integrations = sa.Table(
    "commerce_store_integrations",
    metadata,
    sa.Column("store_id", sa.String, primary_key=True),
    sa.Column("webhook_url", sa.String(500)),
    sa.Column("webhook_since", sa.DateTime(timezone=True)),
    sa.Column("auto_investigate", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("auto_daily_cap", sa.Integer, nullable=False, server_default="10"),
    sa.Column("updated_by", sa.String(128), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
)
intake_events = sa.Table(
    "commerce_intake_events",
    metadata,
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("event_id", sa.String(128), nullable=False),
    sa.Column("kind", sa.String(32), nullable=False),
    sa.Column("key_id", sa.String, nullable=False),
    sa.Column("body_hash", sa.String(64), nullable=False),
    sa.Column("result", JSONB, nullable=False),
    sa.Column("auto_investigated", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint("store_id", "event_id"),
)
webhook_outbox = sa.Table(
    "commerce_webhook_outbox",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("event", sa.String(40), nullable=False),
    sa.Column("dedupe_key", sa.String(200), nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
    sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
    sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("last_error", sa.String(300)),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("delivered_at", sa.DateTime(timezone=True)),
    sa.UniqueConstraint("store_id", "event", "dedupe_key"),
    sa.Index("ix_webhook_outbox_due", "status", "next_attempt_at"),
)
policy_confirmations = sa.Table(
    "commerce_policy_confirmations",
    metadata,
    sa.Column("review_id", sa.String, sa.ForeignKey("commerce_reviews.id"), primary_key=True),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("status", sa.String, nullable=False),
    sa.ForeignKeyConstraint(
        ["store_id", "version"],
        ["commerce_approval_policy_versions.store_id", "commerce_approval_policy_versions.version"],
    ),
    sa.CheckConstraint("status IN ('pending', 'confirmed', 'cancelled')"),
)
refund_receipts = sa.Table(
    "commerce_refund_receipts",
    metadata,
    sa.Column(
        "operation_id",
        sa.String,
        sa.ForeignKey("commerce_operations.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("amount_minor", sa.Integer, nullable=False),
    sa.CheckConstraint("amount_minor > 0"),
)
resolution_followups = sa.Table(
    "commerce_resolution_followups",
    metadata,
    sa.Column(
        "operation_id",
        sa.String,
        sa.ForeignKey("commerce_operations.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("action", sa.String, nullable=False),
    sa.Column("voucher_code", sa.String, unique=True),
    sa.Column("amount_minor", sa.Integer),
    sa.Column("due_at", sa.DateTime(timezone=True)),
    sa.Column("checked_at", sa.DateTime(timezone=True)),
    sa.CheckConstraint(
        "(action = 'voucher' AND voucher_code IS NOT NULL AND amount_minor IS NOT NULL "
        "AND amount_minor > 0 AND due_at IS NULL AND checked_at IS NULL) OR "
        "(action = 'wait_and_recheck' AND voucher_code IS NULL AND amount_minor IS NULL "
        "AND due_at IS NOT NULL)"
    ),
)
replacement_orders = sa.Table(
    "commerce_replacement_orders",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column(
        "operation_id",
        sa.String,
        sa.ForeignKey("commerce_operations.id"),
        nullable=False,
        unique=True,
    ),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("ship_to_address", sa.String(160)),
    sa.Column("ship_to_city", sa.String(80)),
    sa.UniqueConstraint("id", "operation_id"),
)
replacement_lines = sa.Table(
    "commerce_replacement_lines",
    metadata,
    sa.Column("replacement_id", sa.String, nullable=False, primary_key=True),
    sa.Column("variant_id", sa.String, nullable=False, primary_key=True),
    sa.Column("operation_id", sa.String, nullable=False),
    sa.Column("order_id", sa.String, nullable=False),
    sa.Column("quantity", sa.Integer, nullable=False),
    sa.Column(
        "resolution_id", sa.String, sa.ForeignKey("resolutions.id"), nullable=False, unique=True
    ),
    sa.UniqueConstraint("operation_id", "variant_id", "quantity"),
    sa.ForeignKeyConstraint(
        ["replacement_id", "operation_id"],
        ["commerce_replacement_orders.id", "commerce_replacement_orders.operation_id"],
    ),
    sa.ForeignKeyConstraint(
        ["operation_id", "order_id"], ["commerce_operations.id", "commerce_operations.order_id"]
    ),
    sa.ForeignKeyConstraint(
        ["order_id", "variant_id"], ["order_lines.order_id", "order_lines.variant_id"]
    ),
    sa.CheckConstraint("quantity BETWEEN 1 AND 1000"),
)
reservations = sa.Table(
    "commerce_reservations",
    metadata,
    sa.Column("operation_id", sa.String, primary_key=True),
    sa.Column("variant_id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("quantity", sa.Integer, nullable=False),
    sa.ForeignKeyConstraint(
        ["operation_id", "variant_id", "quantity"],
        [
            "commerce_replacement_lines.operation_id",
            "commerce_replacement_lines.variant_id",
            "commerce_replacement_lines.quantity",
        ],
    ),
    sa.ForeignKeyConstraint(
        ["store_id", "variant_id"], ["inventory.store_id", "inventory.variant_id"]
    ),
    sa.CheckConstraint("quantity BETWEEN 1 AND 1000"),
)

jobs = sa.Table(
    "commerce_jobs",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
    sa.Column("action", sa.String, nullable=False),
    sa.Column("operation_id", sa.String),
    sa.Column("status", sa.String, nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
    sa.Column("token", sa.String),
    sa.Column("lease_until", sa.DateTime(timezone=True)),
    sa.Column("outcome", JSONB),
    sa.Column("error_kind", sa.String),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "action IN ('investigate','execute') AND status IN ('queued','running','completed','failed') AND attempts BETWEEN 0 AND 3"
    ),
    sa.CheckConstraint(
        "(action='investigate' AND operation_id IS NULL) OR (action='execute' AND operation_id IS NOT NULL)"
    ),
    sa.CheckConstraint("status != 'running' OR (token IS NOT NULL AND lease_until IS NOT NULL)"),
    sa.CheckConstraint("status != 'completed' OR outcome IS NOT NULL"),
)
sa.Index(
    "uq_commerce_inflight_case",
    jobs.c.case_id,
    unique=True,
    postgresql_where=jobs.c.status.in_(("queued", "running")),
)

# Optional simulated decision routing; immutable limits/pricing and durable call state.
provider_budgets = sa.Table(
    "commerce_provider_budgets",
    metadata,
    sa.Column("id", sa.String(128), primary_key=True),
    sa.Column("limits", JSONB, nullable=False),
    sa.Column("pricing", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)
provider_calls = sa.Table(
    "commerce_provider_calls",
    metadata,
    sa.Column("run_id", sa.String(128), primary_key=True),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
    sa.Column(
        "budget_id", sa.String(128), sa.ForeignKey("commerce_provider_budgets.id"), nullable=False
    ),
    sa.Column("request", JSONB, nullable=False),
    sa.Column("request_hash", sa.String(64), nullable=False),
    sa.Column("state", sa.String, nullable=False),
    sa.Column("reserved_cost_usd", sa.Numeric(20, 8), nullable=False),
    sa.Column("actual_cost_usd", sa.Numeric(20, 8)),
    sa.Column("dispatch_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("result", JSONB),
    sa.Column("effective_choice", sa.String),
    sa.Column("application_status", sa.String, nullable=False, server_default="pending"),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
    sa.Column("finished_at", sa.DateTime(timezone=True)),
    sa.CheckConstraint("state IN ('reserved','dispatching','settled','uncertain','denied')"),
    sa.CheckConstraint("application_status IN ('pending','applied','fallback','stale')"),
    sa.CheckConstraint(
        "effective_choice IS NULL OR effective_choice IN ('present_replacement','staff_review')"
    ),
    sa.CheckConstraint(
        "reserved_cost_usd >= 0 AND (actual_cost_usd IS NULL OR actual_cost_usd >= 0)"
    ),
    sa.CheckConstraint("dispatch_count BETWEEN 0 AND 1"),
    sa.CheckConstraint(
        "state != 'settled' OR (result IS NOT NULL AND actual_cost_usd IS NOT NULL)"
    ),
    sa.CheckConstraint("state != 'uncertain' OR actual_cost_usd IS NULL"),
    sa.CheckConstraint("state != 'denied' OR (dispatch_count=0 AND reserved_cost_usd=0)"),
)

# Optional adaptive read-only investigation. Business writes remain separate.
adaptive_runs = sa.Table(
    "commerce_adaptive_runs",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
    sa.Column("generation", sa.Integer, nullable=False),
    sa.Column("case_revision", sa.BigInteger, nullable=False),
    sa.Column("request", JSONB, nullable=False),
    sa.Column("report", sa.Text, nullable=False),
    sa.Column("contracts", JSONB, nullable=False),
    sa.Column("state", sa.String, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
    sa.Column("context_version", sa.BigInteger, nullable=False, server_default="0"),
    sa.Column("decision_attempts", sa.Integer, nullable=False, server_default="0"),
    sa.Column("tool_attempts", sa.Integer, nullable=False, server_default="0"),
    sa.Column("pending_token", sa.String),
    sa.Column("pending_context", sa.BigInteger),
    sa.Column("terminal", JSONB),
    sa.CheckConstraint("generation > 0 AND case_revision >= 0 AND context_version >= 0"),
    sa.CheckConstraint("state IN ('active','proposed','blocker_reported','review','stale')"),
    sa.CheckConstraint("decision_attempts BETWEEN 0 AND 16 AND tool_attempts BETWEEN 0 AND 12"),
    sa.CheckConstraint(
        "octet_length(report) <= 2000 AND deadline > created_at AND deadline <= created_at + INTERVAL '240 seconds'"
    ),
    sa.CheckConstraint("state = 'active' OR (terminal IS NOT NULL AND pending_token IS NULL)"),
    sa.CheckConstraint(
        "(pending_token IS NULL AND pending_context IS NULL) OR (pending_token IS NOT NULL AND pending_context BETWEEN 1 AND context_version)"
    ),
)
sa.Index(
    "uq_adaptive_active_case",
    adaptive_runs.c.case_id,
    unique=True,
    postgresql_where=adaptive_runs.c.state == "active",
)
investigation_batches = sa.Table(
    "commerce_investigation_batches",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("actor", sa.String(128), nullable=False),
    sa.Column("request_key", sa.String(130), nullable=False),
    sa.Column("selection_hash", sa.String(64), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("mode", sa.String(32), nullable=False),
    sa.Column("model", sa.String),
    sa.Column("entries", JSONB, nullable=False),
    sa.Column("pending_count", sa.Integer, nullable=False),
    sa.UniqueConstraint("store_id", "actor", "request_key", name="uq_batch_request"),
    sa.CheckConstraint(
        "jsonb_typeof(entries) = 'array' AND jsonb_array_length(entries) BETWEEN 1 AND 32 "
        "AND pending_count BETWEEN 0 AND jsonb_array_length(entries)",
        name="ck_batch_entries",
    ),
)
sa.Index(
    "ix_investigation_batches_pending",
    investigation_batches.c.store_id,
    investigation_batches.c.created_at,
    investigation_batches.c.id,
    postgresql_where=investigation_batches.c.pending_count > 0,
)

adaptive_steps = sa.Table(
    "commerce_adaptive_steps",
    metadata,
    sa.Column("run_id", sa.String, sa.ForeignKey("commerce_adaptive_runs.id"), primary_key=True),
    sa.Column("sequence", sa.BigInteger, primary_key=True),
    sa.Column("kind", sa.String, nullable=False),
    sa.Column("data", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("sequence > 0"),
)
adaptive_observations = sa.Table(
    "commerce_adaptive_observations",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("run_id", sa.String, nullable=False),
    sa.Column("step_sequence", sa.BigInteger, nullable=False),
    sa.Column("record", JSONB, nullable=False),
    sa.Column("applied", sa.Boolean, nullable=False),
    sa.UniqueConstraint("run_id", "id"),
    sa.ForeignKeyConstraint(
        ["run_id", "step_sequence"],
        ["commerce_adaptive_steps.run_id", "commerce_adaptive_steps.sequence"],
    ),
)
adaptive_supersessions = sa.Table(
    "commerce_adaptive_supersessions",
    metadata,
    sa.Column("run_id", sa.String, primary_key=True),
    sa.Column("old_id", sa.String, primary_key=True),
    sa.Column("new_id", sa.String, nullable=False),
    sa.ForeignKeyConstraint(
        ["run_id", "old_id"],
        ["commerce_adaptive_observations.run_id", "commerce_adaptive_observations.id"],
    ),
    sa.ForeignKeyConstraint(
        ["run_id", "new_id"],
        ["commerce_adaptive_observations.run_id", "commerce_adaptive_observations.id"],
    ),
)
adaptive_active = sa.Table(
    "commerce_adaptive_active",
    metadata,
    sa.Column("run_id", sa.String, primary_key=True),
    sa.Column("tool", sa.String, primary_key=True),
    sa.Column("stream", sa.String, primary_key=True),
    sa.Column("observation_id", sa.String, nullable=False),
    sa.ForeignKeyConstraint(
        ["run_id", "observation_id"],
        ["commerce_adaptive_observations.run_id", "commerce_adaptive_observations.id"],
    ),
)
adaptive_tool_counts = sa.Table(
    "commerce_adaptive_tool_counts",
    metadata,
    sa.Column("run_id", sa.String, sa.ForeignKey("commerce_adaptive_runs.id"), primary_key=True),
    sa.Column("tool", sa.String, primary_key=True),
    sa.Column("attempts", sa.Integer, nullable=False),
    sa.CheckConstraint("attempts BETWEEN 1 AND 2"),
)

# Stage 3: structurally partitioned jobs and task-specific model-free accounting.
adaptive_jobs = sa.Table(
    "commerce_adaptive_jobs",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column(
        "run_id", sa.String, sa.ForeignKey("commerce_adaptive_runs.id"), nullable=False, unique=True
    ),
    sa.Column("action", sa.String, nullable=False, server_default="adaptive_investigate/v1"),
    sa.Column("status", sa.String, nullable=False, server_default="queued"),
    sa.Column("token", sa.String),
    sa.Column("lease_until", sa.DateTime(timezone=True)),
    sa.Column("claims", sa.Integer, nullable=False, server_default="0"),
    sa.Column("error", sa.String),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "action IN ('adaptive_investigate/v1','multi_agent_investigate/v1') AND status IN ('queued','running','completed','cancelled','failed') AND claims BETWEEN 0 AND 16",
        name="ck_adaptive_jobs_action",
    ),
    sa.CheckConstraint("status!='running' OR (token IS NOT NULL AND lease_until IS NOT NULL)"),
)
adaptive_calls = sa.Table(
    "commerce_adaptive_calls",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("run_id", sa.String, sa.ForeignKey("commerce_adaptive_runs.id"), nullable=False),
    sa.Column("task", sa.String, nullable=False),
    sa.Column("request", JSONB, nullable=False),
    sa.Column("request_hash", sa.String(64), nullable=False),
    sa.Column("context_version", sa.BigInteger, nullable=False),
    sa.Column("state", sa.String, nullable=False),
    sa.Column("dispatch_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("reserved_ms", sa.Integer, nullable=False),
    sa.Column("actual_ms", sa.Integer),
    sa.Column("reserved_cost_usd", sa.Numeric(20, 8), nullable=False, server_default="0"),
    sa.Column("actual_cost_usd", sa.Numeric(20, 8)),
    sa.Column("pricing_version", sa.String, nullable=False),
    sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
    sa.Column("application_status", sa.String, nullable=False, server_default="pending"),
    sa.Column("result", JSONB),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "task='choose_investigation_action/v1' AND state IN ('reserved','dispatching','settled','uncertain')"
    ),
    sa.CheckConstraint(
        "application_status IN ('pending','applied','stale') AND dispatch_count BETWEEN 0 AND 1"
    ),
    sa.CheckConstraint(
        "reserved_ms BETWEEN 1 AND 20000 AND reserved_cost_usd=0 AND (actual_cost_usd IS NULL OR actual_cost_usd=0)"
    ),
    sa.CheckConstraint("actual_ms IS NULL OR actual_ms BETWEEN 0 AND reserved_ms"),
    sa.CheckConstraint(
        "state!='settled' OR (result IS NOT NULL AND actual_ms IS NOT NULL AND actual_cost_usd IS NOT NULL)"
    ),
    sa.CheckConstraint("state!='uncertain' OR (actual_ms IS NULL AND actual_cost_usd IS NULL)"),
    sa.UniqueConstraint("run_id", "context_version"),
)
sa.Index(
    "uq_adaptive_pending_decision",
    adaptive_calls.c.run_id,
    unique=True,
    postgresql_where=sa.text(
        "state IN ('reserved','dispatching') OR (state='settled' AND application_status='pending')"
    ),
)
adaptive_call_events = sa.Table(
    "commerce_adaptive_call_events",
    metadata,
    sa.Column("call_id", sa.String, sa.ForeignKey("commerce_adaptive_calls.id"), primary_key=True),
    sa.Column("sequence", sa.Integer, primary_key=True),
    sa.Column("kind", sa.String, nullable=False),
    sa.Column("data", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

adaptive_sessions = sa.Table(
    "commerce_adaptive_sessions",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("run_id", sa.String, sa.ForeignKey("commerce_adaptive_runs.id"), nullable=False),
    sa.Column("job_id", sa.String, sa.ForeignKey("commerce_adaptive_jobs.id"), nullable=False),
    sa.Column("token", sa.String, nullable=False),
    sa.Column("ordinal", sa.Integer, nullable=False),
    sa.Column("config", JSONB, nullable=False),
    sa.Column("config_hash", sa.String(64), nullable=False),
    sa.Column("generation", sa.Integer, nullable=False),
    sa.Column("case_revision", sa.BigInteger, nullable=False),
    sa.Column("state", sa.String, nullable=False),
    sa.Column("retired", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("reserved_ms", sa.Integer, nullable=False),
    sa.Column("actual_charge_ms", sa.Integer),
    sa.Column("waiting_ms", sa.Integer, nullable=False, server_default="0"),
    sa.Column("load_ms", sa.Integer, nullable=False, server_default="0"),
    sa.Column("inference_ms", sa.Integer, nullable=False, server_default="0"),
    sa.Column("total_ms", sa.Integer, nullable=False, server_default="0"),
    sa.Column("api_charge_usd", sa.Numeric(20, 8), nullable=False, server_default="0"),
    sa.Column("diagnostics", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("run_id", "ordinal"),
    sa.CheckConstraint(
        "ordinal BETWEEN 1 AND 3 AND state IN ('waiting','loading','ready','closed','uncertain','failed') AND reserved_ms BETWEEN 1 AND 150000 AND api_charge_usd=0"
    ),
    sa.CheckConstraint("actual_charge_ms IS NULL OR actual_charge_ms BETWEEN 0 AND reserved_ms"),
    sa.CheckConstraint("waiting_ms>=0 AND load_ms>=0 AND inference_ms>=0 AND total_ms>=0"),
    sa.CheckConstraint("state NOT IN ('ready','closed','failed') OR actual_charge_ms IS NOT NULL"),
)
sa.Index(
    "uq_adaptive_session_pending",
    adaptive_sessions.c.run_id,
    unique=True,
    postgresql_where=sa.text("NOT retired AND state IN ('waiting','loading','ready','uncertain')"),
)
adaptive_session_events = sa.Table(
    "commerce_adaptive_session_events",
    metadata,
    sa.Column(
        "session_id", sa.String, sa.ForeignKey("commerce_adaptive_sessions.id"), primary_key=True
    ),
    sa.Column("sequence", sa.Integer, primary_key=True),
    sa.Column("kind", sa.String, nullable=False),
    sa.Column("data", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

# Model-free specialist decisions and reads, fenced by the parent adaptive job.
specialist_calls = sa.Table(
    "commerce_specialist_calls",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("run_id", sa.String, sa.ForeignKey("commerce_adaptive_runs.id"), nullable=False),
    sa.Column("specialist", sa.String, nullable=False),
    sa.Column("ordinal", sa.Integer, nullable=False),
    sa.Column("created_token", sa.String, nullable=False),
    sa.Column("dispatch_token", sa.String),
    sa.Column("generation", sa.Integer, nullable=False),
    sa.Column("case_revision", sa.BigInteger, nullable=False),
    sa.Column("request", JSONB, nullable=False),
    sa.Column("request_hash", sa.String(64), nullable=False),
    sa.Column("state", sa.String, nullable=False),
    sa.Column("dispatch_count", sa.Integer, nullable=False, server_default="0"),
    sa.Column("decision", JSONB),
    sa.Column("tool", sa.String),
    sa.Column("tool_state", sa.String, nullable=False, server_default="none"),
    sa.Column("observation", JSONB),
    sa.Column("disposition", sa.String, nullable=False, server_default="pending"),
    sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("elapsed_ms", sa.Integer),
    sa.Column("error", sa.String),
    sa.UniqueConstraint("run_id", "specialist", "ordinal"),
    sa.CheckConstraint("specialist IN ('order','shipment') AND ordinal BETWEEN 1 AND 4"),
    sa.CheckConstraint("generation > 0 AND case_revision >= 0 AND request_hash ~ '^[0-9a-f]{64}$'"),
    sa.CheckConstraint(
        "state IN ('reserved','dispatching','settled','uncertain') AND dispatch_count BETWEEN 0 AND 1"
    ),
    sa.CheckConstraint("tool_state IN ('none','reserved','reading','completed','interrupted')"),
    sa.CheckConstraint("disposition IN ('pending','applied','discarded')"),
    sa.CheckConstraint("elapsed_ms IS NULL OR elapsed_ms >= 0"),
    sa.CheckConstraint(
        "(dispatch_count=0 AND dispatch_token IS NULL AND state NOT IN ('dispatching','uncertain')) OR (dispatch_count=1 AND dispatch_token IS NOT NULL AND state!='reserved')"
    ),
)

# Delivery operations: immutable source events and parcel-scoped case bindings.
sa.UniqueConstraint(orders.c.store_id, orders.c.id, name="uq_orders_store_id")
delivery_parcels = sa.Table(
    "commerce_delivery_parcels",
    metadata,
    sa.Column("shipment_id", sa.String, primary_key=True),
    sa.Column("order_id", sa.String, nullable=False),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("city", sa.String, nullable=False),
    sa.Column("delivery_address", sa.String(160)),
    sa.Column("dispatch_origin", sa.String, nullable=False),
    sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("promised_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("feed_available", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Column("reported_nonreceipt", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.ForeignKeyConstraint(["store_id", "order_id"], ["orders.store_id", "orders.id"]),
    sa.ForeignKeyConstraint(["shipment_id", "order_id"], ["shipments.id", "shipments.order_id"]),
    sa.UniqueConstraint("store_id", "shipment_id", "order_id"),
    sa.CheckConstraint("promised_at >= dispatched_at"),
)
sa.Index("ix_delivery_store_promise", delivery_parcels.c.store_id, delivery_parcels.c.promised_at)
carrier_proofs = sa.Table(
    "commerce_carrier_proofs",
    metadata,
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
)
carrier_events = sa.Table(
    "commerce_carrier_events",
    metadata,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column(
        "shipment_id",
        sa.String,
        sa.ForeignKey("commerce_delivery_parcels.shipment_id"),
        nullable=False,
    ),
    sa.Column("source", sa.String(128), nullable=False),
    sa.Column("external_id", sa.String(256), nullable=False),
    sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("status", sa.String, nullable=False),
    sa.Column("verified", sa.Boolean, nullable=False),
    sa.Column("original", JSONB, nullable=False),
    sa.CheckConstraint(
        "status IN ('lost','in_transit','delivered','unknown') AND jsonb_typeof(original)='object'"
    ),
)
sa.Index("ix_carrier_source_identity", carrier_events.c.source, carrier_events.c.external_id)
sa.Index("ix_carrier_parcel_time", carrier_events.c.shipment_id, carrier_events.c.event_at)
delivery_case_links = sa.Table(
    "commerce_delivery_case_links",
    metadata,
    sa.Column("store_id", sa.String, primary_key=True),
    sa.Column("shipment_id", sa.String, primary_key=True),
    sa.Column("order_id", sa.String, nullable=False),
    sa.Column("case_id", sa.String, nullable=False, unique=True),
    sa.Column("active", sa.Boolean, nullable=False),
    sa.UniqueConstraint("store_id", "shipment_id", "case_id", name="uq_delivery_link_case_scope"),
    sa.ForeignKeyConstraint(
        ["store_id", "shipment_id", "order_id"],
        [
            "commerce_delivery_parcels.store_id",
            "commerce_delivery_parcels.shipment_id",
            "commerce_delivery_parcels.order_id",
        ],
    ),
    sa.ForeignKeyConstraint(
        ["case_id", "order_id"], ["commerce_cases.id", "commerce_cases.order_id"]
    ),
)
delivery_triggers = sa.Table(
    "commerce_delivery_triggers",
    metadata,
    sa.Column("store_id", sa.String, primary_key=True),
    sa.Column("shipment_id", sa.String, primary_key=True),
    sa.Column("kind", sa.String, primary_key=True),
    sa.Column("active", sa.Boolean, nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["store_id", "shipment_id"],
        ["commerce_delivery_case_links.store_id", "commerce_delivery_case_links.shipment_id"],
    ),
    sa.CheckConstraint(
        "kind IN ('overdue','nonreceipt','carrier_conflict','customer_claim')",
        name="ck_delivery_trigger_kind",
    ),
)
delivery_claims = sa.Table(
    "commerce_delivery_claims",
    metadata,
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
    sa.Index("ix_delivery_claims_parcel", "store_id", "shipment_id"),
)
conversations = sa.Table(
    "commerce_conversations",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("actor", sa.String(128), nullable=False),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("selected_case_id", sa.String, sa.ForeignKey("commerce_cases.id")),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)
conversation_messages = sa.Table(
    "commerce_conversation_messages",
    metadata,
    sa.Column(
        "conversation_id", sa.String, sa.ForeignKey("commerce_conversations.id"), primary_key=True
    ),
    sa.Column("request_id", sa.String(128), primary_key=True),
    sa.Column("message", sa.String(2000), nullable=False),
    sa.Column("response", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

# Customer identities are authenticated by server configuration; never by model text.
customers = sa.Table(
    "commerce_customers",
    metadata,
    sa.Column("id", sa.String(128), primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("display_name", sa.String(128), nullable=False),
    sa.UniqueConstraint("id", "store_id"),
)
customer_orders = sa.Table(
    "commerce_customer_orders",
    metadata,
    sa.Column("customer_id", sa.String(128), primary_key=True),
    sa.Column("order_id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.UniqueConstraint("order_id"),
    sa.ForeignKeyConstraint(
        ["customer_id", "store_id"], ["commerce_customers.id", "commerce_customers.store_id"]
    ),
    sa.ForeignKeyConstraint(["store_id", "order_id"], ["orders.store_id", "orders.id"]),
)
customer_conversations = sa.Table(
    "commerce_customer_conversations",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column(
        "customer_id", sa.String(128), sa.ForeignKey("commerce_customers.id"), nullable=False
    ),
    sa.Column("selected_order_id", sa.String),
    sa.Column("selected_shipment_id", sa.String),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("id", "customer_id"),
    sa.ForeignKeyConstraint(
        ["customer_id", "selected_order_id"],
        ["commerce_customer_orders.customer_id", "commerce_customer_orders.order_id"],
    ),
    sa.ForeignKeyConstraint(
        ["selected_shipment_id", "selected_order_id"], ["shipments.id", "shipments.order_id"]
    ),
    sa.CheckConstraint("selected_shipment_id IS NULL OR selected_order_id IS NOT NULL"),
)
customer_messages = sa.Table(
    "commerce_customer_messages",
    metadata,
    sa.Column(
        "conversation_id",
        sa.String,
        sa.ForeignKey("commerce_customer_conversations.id"),
        primary_key=True,
    ),
    sa.Column("request_id", sa.String(128), primary_key=True),
    sa.Column("message", sa.String(2000), nullable=False),
    sa.Column("response", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)
customer_reports = sa.Table(
    "commerce_customer_reports",
    metadata,
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("order_id", sa.String, nullable=False),
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("conversation_id", sa.String, nullable=False),
    sa.Column("customer_id", sa.String(128), nullable=False),
    sa.Column("request_id", sa.String(128), nullable=False),
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), nullable=False),
    sa.Column(
        "shipment_id",
        sa.String,
        sa.ForeignKey("commerce_delivery_parcels.shipment_id"),
        nullable=False,
    ),
    sa.Column("message", sa.String(2000), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["customer_id", "order_id"],
        ["commerce_customer_orders.customer_id", "commerce_customer_orders.order_id"],
    ),
    sa.ForeignKeyConstraint(
        ["store_id", "shipment_id", "case_id"],
        [
            "commerce_delivery_case_links.store_id",
            "commerce_delivery_case_links.shipment_id",
            "commerce_delivery_case_links.case_id",
        ],
    ),
    sa.ForeignKeyConstraint(
        ["store_id", "shipment_id", "order_id"],
        [
            "commerce_delivery_parcels.store_id",
            "commerce_delivery_parcels.shipment_id",
            "commerce_delivery_parcels.order_id",
        ],
    ),
    sa.UniqueConstraint("conversation_id", "request_id"),
    sa.ForeignKeyConstraint(
        ["conversation_id", "customer_id"],
        ["commerce_customer_conversations.id", "commerce_customer_conversations.customer_id"],
    ),
)

case_messages = sa.Table(
    "commerce_case_messages",
    metadata,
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
        ["case_id", "order_id"], ["commerce_cases.id", "commerce_cases.order_id"]
    ),
    sa.ForeignKeyConstraint(
        ["customer_id", "store_id"], ["commerce_customers.id", "commerce_customers.store_id"]
    ),
    sa.ForeignKeyConstraint(
        ["customer_id", "order_id"],
        ["commerce_customer_orders.customer_id", "commerce_customer_orders.order_id"],
    ),
    sa.ForeignKeyConstraint(
        ["conversation_id", "customer_id"],
        ["commerce_customer_conversations.id", "commerce_customer_conversations.customer_id"],
    ),
    sa.Index("ix_case_messages_account", "store_id", "customer_id", "created_at"),
)
customer_notifications = sa.Table(
    "commerce_customer_notifications",
    metadata,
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
    sa.CheckConstraint("kind IN ('message', 'status')"),
    sa.Index("ix_customer_notifications_account", "store_id", "customer_id", "created_at"),
)

# Historical tables retained in Alembic metadata to preserve existing audit receipts.
return_cases = sa.Table(
    "commerce_return_cases",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("customer_id", sa.String(128), nullable=False),
    sa.Column("order_id", sa.String, nullable=False),
    sa.Column("variant_id", sa.String, nullable=False),
    sa.Column("conversation_id", sa.String, nullable=False),
    sa.Column("status", sa.String, nullable=False),
    sa.Column("reason", sa.String, nullable=False),
    sa.Column("evidence", JSONB, nullable=False),
    sa.Column("proposal_hash", sa.String(64)),
    sa.Column("approved_by", sa.String(128)),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("order_id", "variant_id"),
    sa.ForeignKeyConstraint(["store_id", "order_id"], ["orders.store_id", "orders.id"]),
    sa.ForeignKeyConstraint(
        ["customer_id", "order_id"],
        ["commerce_customer_orders.customer_id", "commerce_customer_orders.order_id"],
    ),
    sa.ForeignKeyConstraint(
        ["conversation_id", "customer_id"],
        ["commerce_customer_conversations.id", "commerce_customer_conversations.customer_id"],
    ),
    sa.ForeignKeyConstraint(
        ["order_id", "variant_id"], ["order_lines.order_id", "order_lines.variant_id"]
    ),
    info={"historical": True},
)
return_authorizations = sa.Table(
    "commerce_return_authorizations",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column(
        "case_id", sa.String, sa.ForeignKey("commerce_return_cases.id"), nullable=False, unique=True
    ),
    sa.Column("proposal_hash", sa.String(64), nullable=False),
    sa.Column("quantity", sa.Integer, nullable=False),
    sa.Column("confirmed_by", sa.String(128), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    info={"historical": True},
)

catalog_listings = sa.Table(
    "commerce_catalog_listings",
    metadata,
    sa.Column("store_id", sa.String, primary_key=True),
    sa.Column("sku", sa.String, primary_key=True),
    sa.Column("title", sa.String, nullable=False),
    sa.Column("current_image_id", sa.String, nullable=False),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("image_mappings", JSONB, nullable=False),
    sa.Column("supplier_record", JSONB, nullable=False),
    info={"historical": True},
)
catalog_cases = sa.Table(
    "commerce_catalog_cases",
    metadata,
    sa.Column("store_id", sa.String, primary_key=True),
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("sku", sa.String, nullable=False),
    sa.Column("status", sa.String, nullable=False),
    sa.Column("reason", sa.String, nullable=False),
    sa.Column("proposal", JSONB),
    sa.Column("proposal_hash", sa.String(64)),
    sa.Column("approved_by", sa.String(128)),
    sa.ForeignKeyConstraint(
        ["store_id", "sku"], ["commerce_catalog_listings.store_id", "commerce_catalog_listings.sku"]
    ),
    sa.UniqueConstraint("store_id", "sku"),
    info={"historical": True},
)
catalog_relinks = sa.Table(
    "commerce_catalog_relinks",
    metadata,
    sa.Column("store_id", sa.String, primary_key=True),
    sa.Column("case_id", sa.String, primary_key=True),
    sa.Column("proposal_hash", sa.String(64), nullable=False),
    sa.Column("previous_image_id", sa.String, nullable=False),
    sa.Column("saved_image_id", sa.String, nullable=False),
    sa.Column("listing_version", sa.Integer, nullable=False),
    sa.Column("approved_by", sa.String(128), nullable=False),
    sa.Column("confirmed_by", sa.String(128), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["store_id", "case_id"], ["commerce_catalog_cases.store_id", "commerce_catalog_cases.id"]
    ),
    info={"historical": True},
)

customer_intakes = sa.Table(
    "commerce_customer_intakes",
    metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column(
        "conversation_id",
        sa.String,
        sa.ForeignKey("commerce_customer_conversations.id"),
        nullable=False,
    ),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("customer_id", sa.String(128), nullable=False),
    sa.Column("request_id", sa.String(128), nullable=False),
    sa.Column("message", sa.String(2000), nullable=False),
    sa.Column("state", JSONB, nullable=False),
    sa.UniqueConstraint("conversation_id", "request_id", name="uq_customer_intake_request"),
)

delivery_sweeps = sa.Table(
    "commerce_delivery_sweeps",
    metadata,
    sa.Column("store_id", sa.String, primary_key=True),
    sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=False),
)
carrier_claims = sa.Table(
    "commerce_carrier_claims",
    metadata,
    sa.Column("case_id", sa.String, sa.ForeignKey("commerce_cases.id"), primary_key=True),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("reference", sa.String, nullable=False, unique=True),
    sa.Column("draft", JSONB, nullable=False),
    sa.Column("receipt", JSONB, nullable=False),
    sa.Column("actor", sa.String(128), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)


class HalfVector(sa.types.UserDefinedType):
    cache_ok = True

    def __init__(self, dimensions=1024):
        self.dimensions = dimensions

    def get_col_spec(self, **kw):
        return f"halfvec({self.dimensions})"


_POLICY_LANGUAGE_CONFIG = (
    "CASE language WHEN 'fr' THEN 'pg_catalog.french'::regconfig "
    "ELSE 'pg_catalog.english'::regconfig END"
)


policy_clauses = sa.Table(
    "commerce_policy_clauses",
    metadata,
    sa.Column("clause_id", sa.String, primary_key=True),
    sa.Column("document", sa.String, nullable=False),
    sa.Column("document_title", sa.String, nullable=False),
    sa.Column("section", sa.String, nullable=False),
    sa.Column("title", sa.String, nullable=False),
    sa.Column("text", sa.String, nullable=False),
    sa.Column("store_id", sa.String, nullable=False),
    sa.Column("language", sa.String(2), nullable=False),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("effective_from", sa.Date, nullable=False),
    sa.Column("parent_section", sa.String),
    sa.Column("parent_text", sa.String),
    sa.Column("authoritative", sa.Boolean, nullable=False),
    sa.Column("contextual_passage", sa.String, nullable=False),
    sa.Column("embedding_model", sa.String),
    sa.Column("embedding", HalfVector()),
    sa.Column("contextual_embedding", HalfVector()),
    sa.Column(
        "lexical",
        TSVECTOR,
        sa.Computed(
            f"to_tsvector({_POLICY_LANGUAGE_CONFIG}, title || ' ' || text)", persisted=True
        ),
        nullable=False,
    ),
    sa.Column(
        "contextual_lexical",
        TSVECTOR,
        sa.Computed(f"to_tsvector({_POLICY_LANGUAGE_CONFIG}, contextual_passage)", persisted=True),
        nullable=False,
    ),
    sa.CheckConstraint("language IN ('en', 'fr')"),
    sa.CheckConstraint("version > 0"),
    sa.CheckConstraint("(parent_section IS NULL) = (parent_text IS NULL)"),
    sa.CheckConstraint("(embedding_model IS NULL) = (embedding IS NULL)"),
    sa.CheckConstraint("(embedding_model IS NULL) = (contextual_embedding IS NULL)"),
)
sa.Index(
    "commerce_policy_clauses_scope",
    policy_clauses.c.store_id,
    policy_clauses.c.effective_from.desc(),
    policy_clauses.c.version.desc(),
    policy_clauses.c.language,
    postgresql_where=policy_clauses.c.authoritative,
)
for name in ("lexical", "contextual_lexical"):
    sa.Index(
        f"commerce_policy_clauses_{name}_gin",
        policy_clauses.c[name],
        postgresql_using="gin",
        postgresql_where=policy_clauses.c.authoritative,
    )
for name in ("embedding", "contextual_embedding"):
    sa.Index(
        f"commerce_policy_clauses_{name}_hnsw",
        policy_clauses.c[name],
        postgresql_using="hnsw",
        postgresql_ops={name: "halfvec_cosine_ops"},
        postgresql_where=policy_clauses.c.authoritative & policy_clauses.c[name].is_not(None),
    )


public_model_budget = sa.Table(
    "commerce_public_model_budget",
    metadata,
    sa.Column("call_id", sa.Uuid(), primary_key=True),
    sa.Column("reserved_nanos", sa.BigInteger(), nullable=False),
    sa.Column("charged_nanos", sa.BigInteger()),
    sa.Column("settled_at", sa.DateTime(timezone=True)),
    sa.Column("provider_status", sa.String(16)),
    sa.Column("checked_at", sa.DateTime(timezone=True)),
    # Which investigation step made the call. No request content is stored.
    sa.Column("run_id", sa.String(64)),
    sa.Column("step", sa.String(64)),
    sa.Column("model", sa.String(128)),
    sa.CheckConstraint("reserved_nanos > 0 AND charged_nanos >= 0"),
    sa.CheckConstraint("(charged_nanos IS NULL) = (settled_at IS NULL)"),
    sa.Index("ix_commerce_public_model_budget_settled", "settled_at"),
    sa.Index("ix_commerce_public_model_budget_run", "run_id"),
)
