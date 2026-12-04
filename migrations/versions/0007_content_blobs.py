"""Map new logical uploads to per-user content blobs."""

import sqlalchemy as sa
from alembic import op

revision = "0007_content_blobs"
down_revision = "0006_transfer_sessions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "content_blobs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.UniqueConstraint("owner_id", "sha256", name="uq_content_owner_hash"),
    )
    op.execute("ALTER TABLE uploads ADD COLUMN blob_id TEXT REFERENCES content_blobs(id)")
    op.create_index("ix_uploads_blob_id", "uploads", ["blob_id"])


def downgrade():
    raise RuntimeError("Restore a pre-deduplication backup to downgrade the storage format.")
