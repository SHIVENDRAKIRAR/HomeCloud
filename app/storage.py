import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

STORAGE_DIR = Path(__file__).resolve().parents[1] / "data"
MAX_NAME_LENGTH = 200


def validate_filename(filename: str) -> bool:
    return (
        0 < len(filename) <= MAX_NAME_LENGTH
        and not filename.endswith((".", " "))
        and all(ord(character) >= 32 and character not in '/\\<>:"|?*' for character in filename)
    )


def create_folder(storage_dir: Path, owner_id: int, name: str) -> int | None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
        database.execute("PRAGMA foreign_keys = ON")
        cursor = database.execute(
            "INSERT INTO folders (owner_id, name) VALUES (?, ?) ON CONFLICT(owner_id, name) DO NOTHING",
            (owner_id, name),
        )
        return cursor.lastrowid if cursor.rowcount else None


def list_folders(storage_dir: Path, owner_id: int) -> list[dict[str, int | str]]:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        rows = database.execute(
            "SELECT id, name FROM folders WHERE owner_id = ? ORDER BY id", (owner_id,)
        ).fetchall()
    return [{"id": folder_id, "name": name} for folder_id, name in rows]


def delete_empty_folder(
    storage_dir: Path, owner_id: int, folder_id: int
) -> Literal["deleted", "missing", "root", "not_empty"]:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
        database.execute("PRAGMA foreign_keys = ON")
        database.execute("BEGIN IMMEDIATE")
        folder = database.execute(
            "SELECT name FROM folders WHERE id = ? AND owner_id = ?", (folder_id, owner_id)
        ).fetchone()
        if folder is None:
            return "missing"
        if folder[0] == "/":
            return "root"
        if database.execute("SELECT 1 FROM uploads WHERE folder_id = ? LIMIT 1", (folder_id,)).fetchone():
            return "not_empty"

        database.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
    return "deleted"


def resolve_folder(storage_dir: Path, owner_id: int, folder_id: int | None) -> int | None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        if folder_id is None:
            row = database.execute(
                "SELECT id FROM folders WHERE owner_id = ? AND name = '/'", (owner_id,)
            ).fetchone()
        else:
            row = database.execute(
                "SELECT id FROM folders WHERE owner_id = ? AND id = ?", (owner_id, folder_id)
            ).fetchone()
    return row[0] if row else None


def available_filename(
    database: sqlite3.Connection, folder_id: int, filename: str, current_file_id: str | None = None
) -> str:
    suffix = Path(filename).suffix
    stem = filename.removesuffix(suffix)

    candidate = filename
    number = 1
    while database.execute(
        "SELECT 1 FROM uploads WHERE folder_id = ? AND name = ? AND file_id IS NOT ?",
        (folder_id, candidate, current_file_id),
    ).fetchone():
        marker = f" ({number})"
        # Reserve room for the marker and at least one character of the stem.
        kept_suffix = suffix[:MAX_NAME_LENGTH - len(marker) - 1].rstrip(". ")
        kept_stem = stem[:MAX_NAME_LENGTH - len(marker) - len(kept_suffix)]
        candidate = f"{kept_stem}{marker}{kept_suffix}"
        number += 1
    return candidate


def blob_matches(path: Path, digest: str) -> bool:
    if path.is_symlink():
        return False
    try:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == digest
    except FileNotFoundError:
        return False


def publish_upload(
    storage_dir: Path, database: sqlite3.Connection, owner_id: int, filename: str, file_id: str, folder_id: int, digest: str
) -> str:
    database.execute(
        "INSERT INTO content_blobs(id, owner_id, sha256) VALUES (?, ?, ?) "
        "ON CONFLICT(owner_id, sha256) DO NOTHING",
        (file_id, owner_id, digest),
    )
    blob_id = database.execute(
        "SELECT id FROM content_blobs WHERE owner_id=? AND sha256=?", (owner_id, digest)
    ).fetchone()[0]
    if blob_id != file_id:
        if not validate_filename(blob_id):
            raise ValueError("Invalid stored blob ID.")
        if not blob_matches(storage_dir / "blobs" / blob_id, digest):
            # Keep the newly verified bytes. Move all references together, so
            # rollback leaves the staged upload intact for a completion retry.
            database.execute("PRAGMA defer_foreign_keys = ON")
            database.execute("UPDATE content_blobs SET id = ? WHERE id = ?", (file_id, blob_id))
            database.execute("UPDATE uploads SET blob_id = ? WHERE blob_id = ?", (file_id, blob_id))
            database.execute("INSERT INTO pending_blob_deletions (file_id) VALUES (?)", (blob_id,))
            blob_id = file_id

    candidate = available_filename(database, folder_id, filename)
    database.execute(
        "INSERT INTO uploads (name, file_id, folder_id, blob_id) VALUES (?, ?, ?, ?)",
        (candidate, file_id, folder_id, blob_id),
    )
    if blob_id != file_id:
        database.execute("INSERT INTO pending_blob_deletions (file_id) VALUES (?)", (file_id,))
    return candidate


def register_upload(storage_dir: Path, owner_id: int, filename: str, file_id: str, folder_id: int, digest: str) -> str | None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
        database.execute("PRAGMA foreign_keys = ON")
        database.execute("BEGIN IMMEDIATE")
        if database.execute(
            "SELECT 1 FROM folders WHERE id = ? AND owner_id = ?", (folder_id, owner_id)
        ).fetchone() is None:
            return None

        return publish_upload(storage_dir, database, owner_id, filename, file_id, folder_id, digest)


def find_owned_upload(database: sqlite3.Connection, owner_id: int, file_id: str) -> tuple[str, int] | None:
    return database.execute(
        "SELECT uploads.name, uploads.folder_id FROM uploads JOIN folders ON uploads.folder_id = folders.id "
        "WHERE uploads.file_id = ? AND folders.owner_id = ?",
        (file_id, owner_id),
    ).fetchone()


def delete_upload(storage_dir: Path, owner_id: int, file_id: str) -> str | None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
        database.execute("PRAGMA foreign_keys = ON")
        database.execute("BEGIN IMMEDIATE")
        target = owned_blob(database, owner_id, file_id)
        if target is None:
            return None
        _, blob_id = target
        database.execute("DELETE FROM uploads WHERE file_id = ?", (file_id,))
        if not database.execute("SELECT 1 FROM uploads WHERE blob_id = ? LIMIT 1", (blob_id,)).fetchone():
            database.execute("DELETE FROM content_blobs WHERE id = ?", (blob_id,))
            database.execute("INSERT INTO pending_blob_deletions (file_id) VALUES (?)", (blob_id,))
    return blob_id


def update_upload(
    storage_dir: Path, owner_id: int, file_id: str, filename: str | None, folder_id: int | None
) -> dict[str, str | int] | None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
        database.execute("PRAGMA foreign_keys = ON")
        database.execute("BEGIN IMMEDIATE")
        upload = find_owned_upload(database, owner_id, file_id)
        if upload is None:
            return None

        current_name, current_folder = upload
        destination = folder_id if folder_id is not None else current_folder
        if destination != current_folder and database.execute(
            "SELECT 1 FROM folders WHERE id = ? AND owner_id = ?", (destination, owner_id)
        ).fetchone() is None:
            return None

        saved_name = available_filename(database, destination, filename or current_name, file_id)
        database.execute(
            "UPDATE uploads SET name = ?, folder_id = ? WHERE file_id = ?", (saved_name, destination, file_id)
        )
    return {"id": file_id, "filename": saved_name, "folder_id": destination}


def owned_blob(database: sqlite3.Connection, owner_id: int, file_id: str) -> tuple[str, str] | None:
    return database.execute(
        "SELECT uploads.name, COALESCE(uploads.blob_id, uploads.file_id) "
        "FROM uploads JOIN folders ON uploads.folder_id = folders.id "
        "WHERE uploads.file_id = ? AND folders.owner_id = ?",
        (file_id, owner_id),
    ).fetchone()


def download_target(storage_dir: Path, owner_id: int, file_id: str) -> tuple[str, str] | None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        return owned_blob(database, owner_id, file_id)


def list_uploads(storage_dir: Path, folder_id: int) -> list[dict[str, str]]:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        rows = database.execute(
            "SELECT file_id, name FROM uploads WHERE folder_id = ? ORDER BY name", (folder_id,)
        ).fetchall()
    return [{"id": file_id, "filename": name} for file_id, name in rows]
