"""Record which image and which source a visual reading belongs to, once per image."""

from alembic import op
import sqlalchemy as sa

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("commerce_visual_evidence", sa.Column("source", sa.String(32)))
    op.add_column(
        "commerce_visual_evidence",
        sa.Column("image_id", sa.String, sa.ForeignKey("commerce_evidence_images.id")),
    )
    op.create_unique_constraint(
        "uq_visual_evidence_image", "commerce_visual_evidence", ["image_id"]
    )


def downgrade():
    op.drop_constraint("uq_visual_evidence_image", "commerce_visual_evidence")
    op.drop_column("commerce_visual_evidence", "image_id")
    op.drop_column("commerce_visual_evidence", "source")
