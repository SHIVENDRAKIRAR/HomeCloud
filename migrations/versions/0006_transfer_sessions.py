"""Persist resumable transfer offsets and completion receipts."""
from alembic import op

revision = "0006_transfer_sessions"
down_revision = "0005_stable_folder_ids"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE transfers (
            id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
            folder_id INTEGER NOT NULL, filename TEXT NOT NULL,
            size INTEGER NOT NULL CHECK(size >= 0),
            offset INTEGER NOT NULL DEFAULT 0 CHECK(offset BETWEEN 0 AND size),
            saved_name TEXT, sha256 TEXT, touched INTEGER NOT NULL
        )
    """)


def downgrade():
    op.drop_table("transfers")
