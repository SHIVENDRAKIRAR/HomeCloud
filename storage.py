import sqlite3
from contextlib import closing
from pathlib import Path

STORAGE_DIR = Path(__file__).resolve().parent / "data"
ROOT_FOLDER_ID = 1


def validate_filename(filename: str) -> bool:
    return (
        0 < len(filename) <= 200
        and not filename.endswith((".", " "))
        and all(ord(character) >= 32 and character not in '/\\<>:"|?*' for character in filename)
    )


def create_folder(storage_dir: Path, name: str) -> int | None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
        cursor = database.execute(
            "INSERT INTO folders (name) VALUES (?) ON CONFLICT(name) DO NOTHING", (name,)
        )
        return cursor.lastrowid if cursor.rowcount else None


def list_folders(storage_dir: Path) -> list[dict[str, int | str]]:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        rows = database.execute("SELECT id, name FROM folders ORDER BY id").fetchall()
    return [{"id": folder_id, "name": name} for folder_id, name in rows]


def folder_exists(storage_dir: Path, folder_id: int) -> bool:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        row = database.execute("SELECT 1 FROM folders WHERE id = ?", (folder_id,)).fetchone()
    return row is not None


def register_upload(storage_dir: Path, filename: str, file_id: str, folder_id: int) -> str:
    """Reserve the first available display name for the completed upload."""
    suffix = Path(filename).suffix
    stem = filename.removesuffix(suffix)

    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
        database.execute("PRAGMA foreign_keys = ON")
        database.execute("BEGIN IMMEDIATE")

        candidate = filename
        number = 1
        while database.execute(
            "SELECT 1 FROM uploads WHERE folder_id = ? AND name = ?", (folder_id, candidate)
        ).fetchone():
            candidate = f"{stem} ({number}){suffix}"
            number += 1

        database.execute(
            "INSERT INTO uploads (name, file_id, folder_id) VALUES (?, ?, ?)",
            (candidate, file_id, folder_id),
        )
    return candidate


def find_upload_name(storage_dir: Path, file_id: str) -> str | None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        row = database.execute("SELECT name FROM uploads WHERE file_id = ?", (file_id,)).fetchone()
    return row[0] if row else None


def list_uploads(storage_dir: Path, folder_id: int) -> list[dict[str, str]]:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        rows = database.execute(
            "SELECT file_id, name FROM uploads WHERE folder_id = ? ORDER BY name", (folder_id,)
        ).fetchall()
    return [{"id": file_id, "filename": name} for file_id, name in rows]
