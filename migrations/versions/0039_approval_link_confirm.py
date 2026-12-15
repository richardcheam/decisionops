"""Approval links may also carry the separate confirmation step (M17-J)."""

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE commerce_approval_links DROP CONSTRAINT commerce_approval_links_kind_check"
    )
    op.create_check_constraint(
        "ck_approval_link_kind",
        "commerce_approval_links",
        "kind IN ('proposal', 'draft', 'confirm')",
    )


def downgrade():
    op.execute("DELETE FROM commerce_approval_links WHERE kind = 'confirm'")
    op.drop_constraint("ck_approval_link_kind", "commerce_approval_links")
    op.create_check_constraint(
        "commerce_approval_links_kind_check",
        "commerce_approval_links",
        "kind IN ('proposal', 'draft')",
    )
