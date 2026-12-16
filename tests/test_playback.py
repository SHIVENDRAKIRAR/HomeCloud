import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from time import time
from unittest.mock import patch

from app import main
from app.database import upgrade_database
from app.sessions import token_digest
from app.storage import create_folder


class PlaybackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.enterContext(patch.object(main, "STORAGE_DIR", root))
        database_path = root / "uploads.sqlite3"
        upgrade_database(database_path)
        self.tokens = {}
        with closing(sqlite3.connect(database_path)) as database, database:
            for username in ("owner", "other"):
                user_id = database.execute(
                    "INSERT INTO users(username,password_hash) VALUES(?, 'unused')", (username,)
                ).lastrowid
                self.tokens[username] = username.ljust(43, "x")
                database.execute(
                    "INSERT INTO sessions VALUES (?, ?, ?)",
                    (token_digest(self.tokens[username]), user_id, int(time()) + 600),
                )
                if username == "owner":
                    self.owner = user_id
        folder = create_folder(root, self.owner, "/")
        self.video = b"0123456789"
        (root / "blobs").mkdir()
        with closing(sqlite3.connect(database_path)) as database, database:
            for key, name in (("file-one", "clip.MP4"), ("file-two", "other.webm"), ("file-text", "notes.txt")):
                (root / "blobs" / key).write_bytes(self.video)
                database.execute("INSERT INTO uploads(file_id,name,folder_id) VALUES(?,?,?)", (key, name, folder))
        self.path = "/files/file-one/playback"

    async def request(self, method, path, **headers):
        messages = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        await main.app(
            {
                "type": "http", "method": method, "path": path, "query_string": b"",
                "asgi": {"spec_version": "2.4"},
                "http_version": "1.1", "scheme": "https", "server": ("homecloud.test", 443),
                "client": ("127.0.0.1", 10000),
                "headers": [(key.encode(), value.encode()) for key, value in headers.items()],
            },
            receive, send,
        )
        status = messages[0]["status"]
        response_headers = dict(messages[0]["headers"])
        data = b"".join(message.get("body", b"") for message in messages[1:])
        return status, response_headers, data

    async def issue_cookie(self):
        status, headers, _ = await self.request("POST", self.path, authorization="Bearer " + self.tokens["owner"])
        self.assertEqual(status, 204)
        cookie = headers[b"set-cookie"].decode()
        for attribute in ("HttpOnly", "Secure", "SameSite=strict", f"Path={self.path}"):
            self.assertIn(attribute, cookie)
        return cookie.split(";", 1)[0]

    async def test_partial_video_and_existing_download(self):
        cookie = await self.issue_cookie()
        status, headers, data = await self.request("GET", self.path, cookie=cookie, range="bytes=3-5")
        self.assertEqual((status, data), (206, b"345"))
        self.assertEqual(headers[b"content-range"], b"bytes 3-5/10")
        self.assertEqual(headers[b"content-type"], b"video/mp4")
        self.assertEqual(headers[b"cache-control"], b"no-store")
        self.assertTrue(headers[b"content-disposition"].startswith(b"inline"))
        self.assertEqual((await self.request("GET", self.path, cookie=cookie, range="bytes=50-"))[0], 416)
        self.assertEqual((await self.request("HEAD", self.path, cookie=cookie))[2], b"")
        status, headers, data = await self.request("GET", "/files/file-one", authorization="Bearer " + self.tokens["owner"])
        self.assertEqual((status, data), (200, self.video))
        self.assertTrue(headers[b"content-disposition"].startswith(b"attachment"))

    async def test_cookie_scope_and_revocation(self):
        cookie = await self.issue_cookie()
        self.assertEqual((await self.request("GET", self.path))[0], 401)
        self.assertEqual((await self.request("GET", "/files/file-two/playback", cookie=cookie))[0], 401)
        self.assertEqual((await self.request("GET", self.path, cookie=cookie[:-1] + "z"))[0], 401)
        self.assertEqual((await self.request("GET", "/files/file-one", cookie=cookie))[0], 401)
        self.assertEqual((await self.request("POST", self.path, authorization="Bearer " + self.tokens["other"]))[0], 404)
        self.assertEqual((await self.request("POST", "/files/file-text/playback", authorization="Bearer " + self.tokens["owner"]))[0], 415)
        await self.request("POST", "/logout", authorization="Bearer " + self.tokens["owner"])
        self.assertEqual((await self.request("GET", self.path, cookie=cookie))[0], 401)
