"""Prevent reuse of IDs from deleted folders."""

import sqlalchemy as sa
from alembic import op

revision = "0005_stable_folder_ids"
down_revision = "0004_pending_blob_deletions"
branch_labels = None
depends_on = None


def rebuild_folders(*, autoincrement: bool) -> None:
    op.create_table(
        "folders_rebuilt",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id")),
        sa.UniqueConstraint("owner_id", "name", name="uq_folder_owner_name"),
        sqlite_autoincrement=autoincrement,
    )
    op.create_table(
        "uploads_rebuilt",
        sa.Column("file_id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("folder_id", sa.Integer(), sa.ForeignKey("folders_rebuilt.id"), nullable=False),
        sa.UniqueConstraint("folder_id", "name", name="uq_uploads_folder_name"),
    )
    op.execute("INSERT INTO folders_rebuilt (id, name, owner_id) SELECT id, name, owner_id FROM folders")
    op.execute("INSERT INTO uploads_rebuilt (file_id, name, folder_id) SELECT file_id, name, folder_id FROM uploads")
    op.drop_table("uploads")
    op.drop_table("folders")
    op.rename_table("folders_rebuilt", "folders")
    op.rename_table("uploads_rebuilt", "uploads")


def upgrade() -> None:
    rebuild_folders(autoincrement=True)


def downgrade() -> None:
    rebuild_folders(autoincrement=False)
