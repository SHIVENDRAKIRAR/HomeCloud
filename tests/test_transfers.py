import hashlib
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app import transfers
from app.blobs import active_downloads, cleanup_blob, retry_pending_cleanup
from app.database import upgrade_database
from app.storage import MAX_NAME_LENGTH, create_folder, delete_upload, download_target, list_uploads, register_upload, validate_filename


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.db = self.directory / "uploads.sqlite3"
        upgrade_database(self.db)
        with closing(sqlite3.connect(self.db)) as db, db:
            self.owner = db.execute("INSERT INTO users(username,password_hash) VALUES('alice','unused')").lastrowid
        self.folder = create_folder(self.directory, self.owner, "/")

    def start(self, size):
        return transfers.create(self.directory, self.owner, self.folder, "notes.txt", size)["id"]

    def test_duplicate_repairs_missing_or_corrupt_blob(self):
        data = b"original"
        first = self.start(len(data))
        transfers.append(self.directory, self.owner, first, 0, data)
        transfers.complete(self.directory, self.owner, first)
        for damage in ("missing", "same size corruption"):
            with self.subTest(damage=damage):
                _, current = download_target(self.directory, self.owner, first)
                path = self.directory / "blobs" / current
                if damage == "missing":
                    path.unlink()
                else:
                    path.write_bytes(b"damaged!")
                second = self.start(len(data))
                transfers.append(self.directory, self.owner, second, 0, data)
                transfers.complete(self.directory, self.owner, second)
                retry_pending_cleanup(self.directory)
                for key in (first, second):
                    _, blob = download_target(self.directory, self.owner, key)
                    self.assertEqual((self.directory / "blobs" / blob).read_bytes(), data)

    def test_repair_rollback_keeps_staged_bytes_for_retry(self):
        data = b"verified"
        digest = hashlib.sha256(data).hexdigest()
        blobs = self.directory / "blobs"
        blobs.mkdir()
        original = blobs / "file-direct"
        original.write_bytes(data)
        register_upload(self.directory, self.owner, "direct.txt", original.name, self.folder, digest)
        original.unlink()
        key = self.start(len(data))
        args = self.directory, self.owner, key
        transfers.append(*args, 0, data)
        with patch("app.storage.available_filename", side_effect=sqlite3.OperationalError("interrupted")):
            with self.assertRaises(sqlite3.OperationalError):
                transfers.complete(*args)
        self.assertEqual(download_target(self.directory, self.owner, original.name)[1], original.name)
        self.assertFalse(transfers.status(*args)["complete"])
        self.assertEqual((blobs / key).read_bytes(), data)
        transfers.complete(*args)
        self.assertEqual(download_target(self.directory, self.owner, original.name)[1], key)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_sync_failure_does_not_acknowledge_chunk(self):
        args = self.directory, self.owner, self.start(3)
        with patch("app.transfers.os.fsync", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                transfers.append(*args, 0, b"old")
        self.assertEqual(transfers.status(*args)["offset"], 0)
        transfers.append(*args, 0, b"new")
        self.assertEqual(transfers.complete(*args)["sha256"], hashlib.sha256(b"new").hexdigest())

    def test_numbered_names_fit_the_filename_limit(self):
        for name in ("a" * 196 + ".pdf", "a." + "x" * 198):
            names = set()
            for _ in range(3):
                key = transfers.create(self.directory, self.owner, self.folder, name, 0)["id"]
                saved = transfers.complete(self.directory, self.owner, key)["filename"]
                self.assertLessEqual(len(saved), MAX_NAME_LENGTH)
                self.assertTrue(validate_filename(saved))
                names.add(saved)
            self.assertEqual(len(names), 3)

    def test_retry_after_crash_window(self):
        key = self.start(6)
        args = (self.directory, self.owner, key)
        transfers.append(*args, 0, b"abc")
        path = self.directory / "blobs" / key
        with path.open("ab") as staged:
            staged.write(b"uncommitted tail")
        self.assertEqual(transfers.status(*args)["offset"], 3)
        with self.assertRaises(transfers.TransferConflict) as duplicate:
            transfers.append(*args, 0, b"abc")
        self.assertEqual(duplicate.exception.args[0]["offset"], 3)
        self.assertEqual(list_uploads(self.directory, self.folder), [])
        transfers.append(*args, 3, b"def")
        receipt = transfers.complete(*args)
        self.assertEqual(transfers.complete(*args), receipt)
        self.assertEqual(path.read_bytes(), b"abcdef")
        self.assertEqual(receipt["sha256"], hashlib.sha256(b"abcdef").hexdigest())

    def test_concurrent_retries_and_isolation(self):
        key = self.start(1)
        args = (self.directory, self.owner, key)
        def append_once(_):
            try:
                transfers.append(*args, 0, b"a")
                return 200
            except transfers.TransferConflict:
                return 409
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(append_once, range(2))), [200, 409])
        with self.assertRaises(transfers.TransferNotFound):
            transfers.complete(self.directory, self.owner + 1, key)

    def test_cleanup_preserves_completed_files(self):
        first, second, partial = self.start(0), self.start(0), self.start(4)
        transfers.append(self.directory, self.owner, partial, 0, b"x")
        for key, name in [(first, "notes.txt"), (second, "notes (1).txt")]:
            self.assertEqual(transfers.complete(self.directory, self.owner, key)["filename"], name)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE transfers SET touched=0")
        transfers.cleanup_expired(self.directory)
        self.assertFalse((self.directory / "blobs" / partial).exists())
        self.assertTrue((self.directory / "blobs" / first).is_file())
        self.assertEqual(len(list_uploads(self.directory, self.folder)), 2)

    def test_shared_blob_lifetime_and_account_isolation(self):
        data = b"identical bytes"
        first, second = self.start(len(data)), self.start(len(data))

        def send(key):
            transfers.append(self.directory, self.owner, key, 0, data)
            return transfers.complete(self.directory, self.owner, key)

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(send, (first, second)))
        self.assertEqual({result["filename"] for result in results}, {"notes.txt", "notes (1).txt"})
        _, blob = download_target(self.directory, self.owner, first)
        self.assertEqual(download_target(self.directory, self.owner, second)[1], blob)
        self.assertEqual([path.name for path in (self.directory / "blobs").iterdir()], [blob])

        with closing(sqlite3.connect(self.db)) as db, db:
            other = db.execute("INSERT INTO users(username,password_hash) VALUES('bob','unused')").lastrowid
        other_folder = create_folder(self.directory, other, "/")
        other_blob = "file-bob"
        (self.directory / "blobs" / other_blob).write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        register_upload(self.directory, other, "notes.txt", other_blob, other_folder, digest)
        self.assertEqual(download_target(self.directory, other, other_blob)[1], other_blob)
        self.assertIsNone(download_target(self.directory, other, first))

        path = (self.directory / "blobs" / blob).resolve()
        delete_upload(self.directory, self.owner, blob)
        cleanup_blob(self.directory, blob)
        self.assertEqual(path.read_bytes(), data)
        remaining = second if blob == first else first
        self.assertEqual(download_target(self.directory, self.owner, remaining)[1], blob)
        active_downloads[path] += 1
        try:
            delete_upload(self.directory, self.owner, remaining)
            cleanup_blob(self.directory, blob)
            self.assertTrue(path.exists())
        finally:
            del active_downloads[path]
        retry_pending_cleanup(self.directory)
        self.assertFalse(path.exists())
        self.assertTrue((self.directory / "blobs" / other_blob).exists())
