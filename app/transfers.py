"""Owner-scoped staged blobs. SQLite publishes only fully committed files."""
import hashlib
import logging
import os
import sqlite3
from contextlib import closing, contextmanager
from errno import ENOSPC
from time import time
from uuid import uuid4

from app.blobs import check_upload_space, cleanup_blob, write_upload_chunk
from app.storage import publish_upload

CHUNK_BYTES = 4 * 1024 * 1024
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
RETENTION = 24 * 3600
logger = logging.getLogger(__name__)


class TransferError(Exception):
    """A rejected operation with a client-readable reason."""


class TransferNotFound(TransferError):
    pass


class TransferConflict(TransferError):
    pass


class InsufficientSpace(TransferError):
    pass


@contextmanager
def connection(directory, *, write=False):
    try:
        with closing(sqlite3.connect(directory / "uploads.sqlite3")) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
    except (OSError, sqlite3.OperationalError) as error:
        if getattr(error, "errno", None) == ENOSPC or getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
            raise InsufficientSpace("Insufficient free storage.") from error
        raise


def cleanup_expired(directory):
    with connection(directory, write=True) as db:
        cutoff = int(time()) - RETENTION
        expired = db.execute("SELECT id, saved_name FROM transfers WHERE touched < ?", (cutoff,)).fetchall()
        for row in expired:
            if row["saved_name"] is None:
                try:
                    (directory / "blobs" / row["id"]).unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not clean up expired transfer %s.", row["id"], exc_info=True)
                    continue
            db.execute("DELETE FROM transfers WHERE id=?", (row["id"],))


def create(directory, owner, folder, name, size):
    cleanup_expired(directory)
    with connection(directory, write=True) as db:
        if not db.execute("SELECT 1 FROM folders WHERE id=? AND owner_id=?", (folder, owner)).fetchone():
            raise TransferNotFound("Folder not found.")
        transfer_id = "transfer-" + uuid4().hex
        db.execute("INSERT INTO transfers(id,owner_id,folder_id,filename,size,touched) VALUES(?,?,?,?,?,?)",
                   (transfer_id, owner, folder, name, size, int(time())))
    return {"id": transfer_id, "offset": 0, "size": size, "chunk_size": CHUNK_BYTES}


def lookup(db, owner, transfer_id):
    row = db.execute("SELECT * FROM transfers WHERE id=? AND owner_id=?", (transfer_id, owner)).fetchone()
    if row is None:
        raise TransferNotFound("Transfer not found.")
    return row


def status(directory, owner, transfer_id):
    with connection(directory) as db:
        row = lookup(db, owner, transfer_id)
        return {"id": row["id"], "offset": row["offset"], "size": row["size"], "complete": row["saved_name"] is not None}


@contextmanager
def staged_blob(directory, row):
    blobs = directory / "blobs"
    blobs.mkdir(exist_ok=True)
    path = blobs / row["id"]
    if path.is_symlink():
        raise TransferConflict("Invalid staged upload.")
    if not path.exists() and row["offset"]:
        raise TransferConflict("Staged upload is missing committed bytes.")
    with path.open("r+b" if path.exists() else "x+b") as stream:
        length = stream.seek(0, os.SEEK_END)
        if length < row["offset"]:
            raise TransferConflict("Staged upload is missing committed bytes.")
        stream.truncate(row["offset"])
        stream.seek(row["offset"])
        yield stream


def append(directory, owner, transfer_id, offset, chunk):
    with connection(directory, write=True) as db:
        row = lookup(db, owner, transfer_id)
        if row["saved_name"] is not None or row["offset"] != offset:
            raise TransferConflict({"message": "Check the committed offset.", "offset": row["offset"]})
        end = offset + len(chunk)
        if not chunk or end > row["size"]:
            raise TransferError("Chunk must fit the remaining file size.")
        with staged_blob(directory, row) as stream:
            write_upload_chunk(directory, stream, chunk)
            os.fsync(stream.fileno())
        db.execute("UPDATE transfers SET offset=?, touched=? WHERE id=?", (end, int(time()), transfer_id))
    return {"offset": end}


def complete(directory, owner, transfer_id):
    with connection(directory, write=True) as db:
        row = lookup(db, owner, transfer_id)
        name, digest = row["saved_name"], row["sha256"]
        if name is None:
            if row["offset"] != row["size"]:
                raise TransferConflict("Upload is incomplete.")
            if not db.execute("SELECT 1 FROM folders WHERE id=? AND owner_id=?", (row["folder_id"], owner)).fetchone():
                raise TransferNotFound("Destination folder was deleted.")
            check_upload_space(directory)
            with staged_blob(directory, row) as stream:
                stream.seek(0)
                hasher = hashlib.sha256()
                while block := stream.read(1024 * 1024):
                    hasher.update(block)
                digest = hasher.hexdigest()
            name = publish_upload(directory, db, owner, row["filename"], transfer_id, row["folder_id"], digest)
            db.execute("UPDATE transfers SET saved_name=?,sha256=?,touched=? WHERE id=?", (name, digest, int(time()), transfer_id))
    cleanup_blob(directory, transfer_id)
    return {"id": transfer_id, "filename": name, "size": row["size"], "sha256": digest}
