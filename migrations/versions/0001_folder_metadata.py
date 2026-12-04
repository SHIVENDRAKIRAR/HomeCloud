"""Assign existing uploads to a root folder."""

import sqlalchemy as sa
from alembic import op

revision = "0001_folder_metadata"
down_revision = None
branch_labels = None
depends_on = None

ROOT_FOLDER_ID = 1


def upgrade() -> None:
    connection = op.get_bind()
    has_legacy_uploads = sa.inspect(connection).has_table("uploads")

    folders = op.create_table(
        "folders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
    )
    op.bulk_insert(folders, [{"id": ROOT_FOLDER_ID, "name": "/"}])

    new_table = "uploads_new" if has_legacy_uploads else "uploads"
    op.create_table(
        new_table,
        sa.Column("file_id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "folder_id",
            sa.Integer(),
            sa.ForeignKey("folders.id"),
            nullable=False,
            server_default=sa.text(str(ROOT_FOLDER_ID)),
        ),
        sa.UniqueConstraint("folder_id", "name", name="uq_uploads_folder_name"),
    )

    if has_legacy_uploads:
        op.execute("INSERT INTO uploads_new (file_id, name) SELECT file_id, name FROM uploads")
        op.drop_table("uploads")
        op.rename_table("uploads_new", "uploads")


def downgrade() -> None:
    connection = op.get_bind()
    other_folders = connection.execute(
        sa.text("SELECT 1 FROM folders WHERE id <> :root LIMIT 1"), {"root": ROOT_FOLDER_ID}
    ).first()
    if other_folders is not None:
        raise RuntimeError("Cannot downgrade while non-root folders exist.")

    op.create_table(
        "uploads_legacy",
        sa.Column("name", sa.Text(), primary_key=True),
        sa.Column("file_id", sa.Text(), unique=True, nullable=False),
    )
    op.execute("INSERT INTO uploads_legacy (name, file_id) SELECT name, file_id FROM uploads")
    op.drop_table("uploads")
    op.rename_table("uploads_legacy", "uploads")
    op.drop_table("folders")
