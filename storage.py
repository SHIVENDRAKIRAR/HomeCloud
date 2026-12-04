import sqlite3
from contextlib import closing
from pathlib import Path

STORAGE_DIR = Path(__file__).resolve().parent / "data"


def validate_filename(filename: str) -> bool:
    return (
        0 < len(filename) <= 200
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


def available_filename(database: sqlite3.Connection, folder_id: int, filename: str) -> str:
    suffix = Path(filename).suffix
    stem = filename.removesuffix(suffix)

    candidate = filename
    number = 1
    while database.execute(
        "SELECT 1 FROM uploads WHERE folder_id = ? AND name = ?", (folder_id, candidate)
    ).fetchone():
        candidate = f"{stem} ({number}){suffix}"
        number += 1
    return candidate


def register_upload(storage_dir: Path, filename: str, file_id: str, folder_id: int) -> str:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
        database.execute("PRAGMA foreign_keys = ON")
        database.execute("BEGIN IMMEDIATE")
        candidate = available_filename(database, folder_id, filename)
        database.execute(
            "INSERT INTO uploads (name, file_id, folder_id) VALUES (?, ?, ?)",
            (candidate, file_id, folder_id),
        )
    return candidate


def find_upload_name(storage_dir: Path, owner_id: int, file_id: str) -> str | None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        row = database.execute(
            "SELECT uploads.name FROM uploads JOIN folders ON uploads.folder_id = folders.id "
            "WHERE uploads.file_id = ? AND folders.owner_id = ?",
            (file_id, owner_id),
        ).fetchone()
    return row[0] if row else None


def list_uploads(storage_dir: Path, folder_id: int) -> list[dict[str, str]]:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        rows = database.execute(
            "SELECT file_id, name FROM uploads WHERE folder_id = ? ORDER BY name", (folder_id,)
        ).fetchall()
    return [{"id": file_id, "filename": name} for file_id, name in rows]
