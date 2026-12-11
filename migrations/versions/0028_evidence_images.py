"""Store sanitised customer and carrier images, and widen the visual evidence kinds."""

from alembic import op
import sqlalchemy as sa

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

KINDS = "'slip', 'damage', 'wrong_item', 'label', 'proof_of_delivery', 'signature'"


def upgrade():
    op.create_table(
        "commerce_evidence_images",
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
        sa.CheckConstraint("source IN ('customer_photo', 'carrier')", name="ck_evidence_source"),
        sa.CheckConstraint(
            "kind IN ('damage', 'wrong_item', 'label', 'proof_of_delivery', 'signature')",
            name="ck_evidence_kind",
        ),
        sa.CheckConstraint(
            "source <> 'customer_photo' OR customer_id IS NOT NULL", name="ck_evidence_owner"
        ),
        sa.CheckConstraint("octet_length(content) BETWEEN 24 AND 2000000", name="ck_evidence_size"),
    )
    op.create_index("ix_evidence_images_case", "commerce_evidence_images", ["case_id"])
    op.execute(
        "ALTER TABLE commerce_visual_evidence DROP CONSTRAINT commerce_visual_evidence_kind_check"
    )
    op.execute(
        f"ALTER TABLE commerce_visual_evidence ADD CONSTRAINT commerce_visual_evidence_kind_check "
        f"CHECK (kind IN ({KINDS}))"
    )


def downgrade():
    op.execute(
        "ALTER TABLE commerce_visual_evidence DROP CONSTRAINT commerce_visual_evidence_kind_check"
    )
    op.execute(
        "ALTER TABLE commerce_visual_evidence ADD CONSTRAINT commerce_visual_evidence_kind_check "
        "CHECK (kind IN ('slip', 'damage'))"
    )
    op.drop_index("ix_evidence_images_case", "commerce_evidence_images")
    op.drop_table("commerce_evidence_images")
