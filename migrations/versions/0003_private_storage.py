"""Add sessions and private folder ownership."""

import sqlalchemy as sa
from alembic import op

revision = "0003_private_storage"
down_revision = "0002_user_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sessions",
        sa.Column("token_hash", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.Integer(), nullable=False),
    )
    op.create_index("ix_sessions_expiry", "sessions", ["expires_at"])

    op.create_table(
        "folders_private",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id")),
        sa.UniqueConstraint("owner_id", "name", name="uq_folder_owner_name"),
    )
    op.create_table(
        "uploads_private",
        sa.Column("file_id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("folder_id", sa.Integer(), sa.ForeignKey("folders_private.id"), nullable=False),
        sa.UniqueConstraint("folder_id", "name", name="uq_uploads_folder_name"),
    )
    op.execute("INSERT INTO folders_private (id, name) SELECT id, name FROM folders")
    op.execute("INSERT INTO uploads_private SELECT file_id, name, folder_id FROM uploads")
    op.drop_table("uploads")
    op.drop_table("folders")
    op.rename_table("folders_private", "folders")
    op.rename_table("uploads_private", "uploads")


def downgrade() -> None:
    raise RuntimeError("Restore a pre-migration backup to return to the shared file index.")
