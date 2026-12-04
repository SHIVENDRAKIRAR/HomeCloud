"""Add local user accounts."""

import sqlalchemy as sa
from alembic import op

revision = "0002_user_accounts"
down_revision = "0001_folder_metadata"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(32, collation="NOCASE"), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("users")
