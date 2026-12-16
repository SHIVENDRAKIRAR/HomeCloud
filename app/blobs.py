import logging
import sqlite3
from collections import Counter
from contextlib import closing
from errno import ENOSPC
from pathlib import Path
from shutil import disk_usage
from threading import Lock
from typing import BinaryIO

from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse
from starlette.types import Receive, Scope, Send

from app.storage import validate_filename

logger = logging.getLogger(__name__)
MIN_FREE_DISK_BYTES = 64 * 1024 * 1024
upload_write_lock = Lock()
download_lock = Lock()
active_downloads: Counter[Path] = Counter()


def check_upload_space(directory: Path, incoming_bytes: int = 0) -> None:
    if disk_usage(directory).free - incoming_bytes < MIN_FREE_DISK_BYTES:
        raise OSError(ENOSPC, "Upload would cross the free-space limit.")


def write_upload_chunk(directory: Path, output: BinaryIO, chunk: bytes) -> None:
    with upload_write_lock:
        check_upload_space(directory, len(chunk))
        output.write(chunk)
        output.flush()


def cleanup_blob(storage_dir: Path, file_id: str) -> None:
    if not validate_filename(file_id):
        logger.warning("Skipped cleanup for an invalid stored file ID.")
        return

    path = (storage_dir / "blobs").resolve() / file_id
    try:
        with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database, database:
            database.execute("BEGIN IMMEDIATE")
            pending = database.execute(
                "SELECT 1 FROM pending_blob_deletions WHERE file_id = ?", (file_id,)
            ).fetchone()
            if pending is None:
                return
            still_in_use = database.execute(
                "SELECT 1 FROM uploads WHERE blob_id = ? OR (file_id = ? AND blob_id IS NULL)",
                (file_id, file_id),
            ).fetchone()
            with download_lock:
                if active_downloads[path]:
                    return
                # Another cleanup attempt may already have removed the file.
                if still_in_use is None:
                    path.unlink(missing_ok=True)
            database.execute("DELETE FROM pending_blob_deletions WHERE file_id = ?", (file_id,))
    except (OSError, sqlite3.Error):
        logger.warning("Blob cleanup will retry on restart for %s.", file_id, exc_info=True)


def retry_pending_cleanup(storage_dir: Path) -> None:
    with closing(sqlite3.connect(storage_dir / "uploads.sqlite3")) as database:
        pending = database.execute("SELECT file_id FROM pending_blob_deletions").fetchall()
    for (file_id,) in pending:
        cleanup_blob(storage_dir, file_id)


class DownloadResponse(FileResponse):
    def __init__(self, storage_dir: Path, file_id: str, filename: str, *, video_type: str | None = None) -> None:
        self.storage_dir = storage_dir
        self.file_id = file_id
        self.blob_path = (storage_dir / "blobs").resolve() / file_id
        super().__init__(
            self.blob_path,
            filename=filename,
            media_type=video_type or "application/octet-stream",
            content_disposition_type="inline" if video_type else "attachment",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Cross-Origin-Resource-Policy": "same-origin",
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        with download_lock:
            available = not self.blob_path.is_symlink() and self.blob_path.is_file()
            if available:
                active_downloads[self.blob_path] += 1
        if not available:
            await JSONResponse({"detail": "File not found."}, status_code=404)(scope, receive, send)
            return

        try:
            await super().__call__(scope, receive, send)
        finally:
            with download_lock:
                active_downloads[self.blob_path] -= 1
                last_download = active_downloads[self.blob_path] == 0
                if last_download:
                    del active_downloads[self.blob_path]
            if last_download:
                await run_in_threadpool(cleanup_blob, self.storage_dir, self.file_id)
