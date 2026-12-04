"""Keep pending blob deletions across restarts."""

import sqlalchemy as sa
from alembic import op

revision = "0004_pending_blob_deletions"
down_revision = "0003_private_storage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("pending_blob_deletions", sa.Column("file_id", sa.Text(), primary_key=True))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM pending_blob_deletions LIMIT 1")).first():
        raise RuntimeError("Finish pending file cleanup before downgrading.")
    op.drop_table("pending_blob_deletions")
