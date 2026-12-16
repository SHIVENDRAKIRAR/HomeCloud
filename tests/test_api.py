import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app import main
from app.accounts import claim_existing_files, create_account
from app.database import upgrade_database
from app.sessions import open_session
from app.storage import download_target


class ApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.enterContext(patch.object(main, "STORAGE_DIR", self.root))
        self.db = self.root / "uploads.sqlite3"
        upgrade_database(self.db)
        self.password = "temporary-test-password"
        create_account(self.db, "alice", self.password)
        self.token = open_session(self.db, "alice", self.password)

    async def request(self, method, url, expected, body=b""):
        path, _, query = url.partition("?")
        headers = [(b"authorization", f"Bearer {self.token}".encode())]
        if isinstance(body, dict):
            headers.append((b"content-type", b"application/json"))
            body = json.dumps(body).encode()
        messages = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            messages.append(message)

        await main.app({
            "type": "http", "asgi": {"spec_version": "2.4"}, "method": method, "path": path, "query_string": query.encode(),
            "headers": headers, "scheme": "http", "server": ("127.0.0.1", 8001),
            "client": ("127.0.0.1", 1234), "http_version": "1.1",
        }, receive, send)
        data = b"".join(m.get("body", b"") for m in messages)
        self.assertEqual(messages[0]["status"], expected, data[:200])
        if dict(messages[0]["headers"]).get(b"content-type") == b"application/json":
            return json.loads(data)
        return data

    async def test_browser_entry_point_and_assets(self):
        page = await self.request("GET", "/", 200)
        for path in ("/static/styles.css", "/static/app.js"):
            self.assertIn(path.encode(), page)
            self.assertTrue(await self.request("GET", path, 200))

    async def test_direct_upload_move_and_delete(self):
        folder = await self.request("POST", "/folders?name=work", 201)
        folder_id = folder["id"]
        saved = await self.request("POST", "/uploads?filename=notes.txt", 201, b"hello")
        url = "/files/" + saved["id"]
        await self.request("PATCH", url, 200, {"filename": "draft.txt", "folder_id": folder_id})
        self.assertEqual(await self.request("GET", "/files", 200), [])
        self.assertEqual(await self.request("GET", url, 200), b"hello")
        await self.request("DELETE", f"/folders/{folder_id}", 409)
        await self.request("DELETE", url, 204)
        await self.request("GET", url, 404)
        await self.request("DELETE", f"/folders/{folder_id}", 204)
        self.assertFalse(list((self.root / "blobs").iterdir()))

    async def test_transfer_conflicts_and_repeated_completion(self):
        transfer = await self.request("POST", "/transfers", 201, {"filename": "a.txt", "size": 3})
        path = "/transfers/" + transfer["id"]
        await self.request("POST", path + "/complete", 409)
        chunk = path + "/chunks?offset=0"
        await self.request("PUT", chunk, 400, b"long")
        await self.request("PUT", chunk, 200, b"abc")
        conflict = await self.request("PUT", chunk, 409, b"abc")
        self.assertEqual(conflict["detail"]["offset"], 3)
        saved = await self.request("POST", path + "/complete", 200)
        self.assertEqual(await self.request("POST", path + "/complete", 200), saved)
        self.assertEqual(len(await self.request("GET", "/files", 200)), 1)

    async def test_other_account_cannot_read_move_or_delete(self):
        saved = await self.request("POST", "/uploads?filename=private.txt", 201, b"private")
        transfer = await self.request("POST", "/transfers", 201, {"filename": "a.txt", "size": 1})
        url = "/files/" + saved["id"]
        await asyncio.to_thread(create_account, self.db, "bob", self.password)
        self.token = await asyncio.to_thread(open_session, self.db, "bob", self.password)
        self.assertEqual(await self.request("GET", "/files", 200), [])
        await self.request("GET", url, 404)
        await self.request("PATCH", url, 404, {"filename": "edited.txt"})
        await self.request("DELETE", url, 404)
        await self.request("GET", "/transfers/" + transfer["id"], 404)

    async def test_filename_and_chunk_limits(self):
        await self.request("POST", "/uploads?filename=..%2Fbad", 400, b"x")
        await self.request("POST", "/transfers", 400, {"filename": "bad.", "size": 1})
        await self.request("POST", "/transfers", 422, {"filename": "x", "size": 104857601})
        transfer = await self.request("POST", "/transfers", 201, {"filename": "x", "size": 5000000})
        path = "/transfers/" + transfer["id"]
        await self.request("PUT", path + "/chunks?offset=0", 413, bytes(4194305))
        self.assertEqual((await self.request("GET", path, 200))["offset"], 0)

    async def test_expired_session_and_login(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE sessions SET expires_at=0")
        await self.request("GET", "/folders", 401)
        await self.request("POST", "/login", 401, {"username": "alice", "password": "wrong"})
        result = await self.request("POST", "/login", 200, {"username": "alice", "password": self.password})
        self.token = result["access_token"]
        await self.request("GET", "/folders", 200)
        await self.request("POST", "/logout", 204)
        await self.request("GET", "/folders", 401)


class UpgradeTests(unittest.TestCase):
    def test_legacy_data_requires_explicit_claim(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "uploads.sqlite3"
        (root / "blobs").mkdir()
        original = root / "blobs" / "file-old"
        original.write_bytes(b"legacy bytes")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE uploads(name TEXT PRIMARY KEY, file_id TEXT UNIQUE NOT NULL)")
            db.execute("INSERT INTO uploads VALUES ('old notes.txt','file-old')")
        upgrade_database(path)
        upgrade_database(path)
        owner = create_account(path, "alice", "temporary-test-password")
        self.assertIsNone(download_target(root, owner, original.name))
        claim_existing_files(path, "alice")
        self.assertEqual(download_target(root, owner, original.name), ("old notes.txt", original.name))
        self.assertEqual(original.read_bytes(), b"legacy bytes")
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
