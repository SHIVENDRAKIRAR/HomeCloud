import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

STORAGE_DIR = Path(__file__).resolve().parent / "data"


def validate_filename(filename: str) -> bool:
    return (
        0 < len(filename) <= 200
        and not filename.endswith((".", " "))
        and all(ord(character) >= 32 and character not in '/\\<>:"|?*' for character in filename)
    )


def register_upload(storage_dir: Path, filename: str, file_id: str) -> str:
    """Reserve the first available display name for the completed upload."""
    suffix = Path(filename).suffix
    stem = filename.removesuffix(suffix)

    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
        database.execute("BEGIN IMMEDIATE")
        database.execute(
            "CREATE TABLE IF NOT EXISTS uploads (name TEXT PRIMARY KEY, file_id TEXT UNIQUE NOT NULL)"
        )

        candidate = filename
        number = 1
        while database.execute("SELECT 1 FROM uploads WHERE name = ?", (candidate,)).fetchone():
            candidate = f"{stem} ({number}){suffix}"
            number += 1

        database.execute("INSERT INTO uploads (name, file_id) VALUES (?, ?)", (candidate, file_id))
    return candidate


@contextmanager
def open_upload_index(storage_dir: Path) -> Iterator[sqlite3.Connection | None]:
    database_path = storage_dir / "uploads.sqlite3"
    if not database_path.is_file():
        yield None
        return

    with closing(sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)) as database:
        table = database.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'uploads'"
        ).fetchone()
        yield database if table else None


def find_upload_name(storage_dir: Path, file_id: str) -> str | None:
    with open_upload_index(storage_dir) as database:
        if database is None:
            return None
        row = database.execute("SELECT name FROM uploads WHERE file_id = ?", (file_id,)).fetchone()
    return row[0] if row else None


def list_uploads(storage_dir: Path) -> list[dict[str, str]]:
    with open_upload_index(storage_dir) as database:
        if database is None:
            return []
        rows = database.execute("SELECT file_id, name FROM uploads ORDER BY name").fetchall()
    return [{"id": file_id, "filename": name} for file_id, name in rows]
