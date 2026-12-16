"""Run with python -m benchmarks.run from the repository root."""
import hashlib
import json
import platform
import socket
import tempfile
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from statistics import median
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import uvicorn

from app import main
from app.accounts import create_account
from app.database import upgrade_database

MIB = 1024 ** 2


@contextmanager
def server(root):
    previous = main.STORAGE_DIR
    main.STORAGE_DIR = root
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            config = uvicorn.Config(main.app, log_level="warning", access_log=False)
            instance = uvicorn.Server(config)
            thread = Thread(target=instance.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                deadline = monotonic() + 20
                while not instance.started:
                    if not thread.is_alive() or monotonic() > deadline:
                        raise RuntimeError("Server failed to start")
                    sleep(0.02)
                yield sock.getsockname()[1]
            finally:
                instance.should_exit = True
                thread.join(15)
                if thread.is_alive():
                    raise RuntimeError("Server failed to stop")
    finally:
        main.STORAGE_DIR = previous


class Client:
    def __init__(self, port):
        self.port = port
        self.headers = {}

    def request(self, method, path, body=None):
        headers = self.headers.copy()
        if isinstance(body, dict):
            body = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn = HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            data = response.read()
            if response.status >= 400:
                raise RuntimeError(response.status, data[:200])
            if response.getheader("Content-Type") == "application/json":
                return json.loads(data)
            return data
        finally:
            conn.close()

    def upload(self, data):
        transfer = self.request("POST", "/transfers", {"filename": "sample.bin", "size": len(data)})
        path = "/transfers/" + transfer["id"]
        chunk = transfer["chunk_size"]
        sent = 0
        while sent < len(data):
            part = data[sent:sent + chunk]
            result = self.request("PUT", f"{path}/chunks?offset={sent}", part)
            sent += len(part)
            if result["offset"] != sent:
                raise RuntimeError("Unexpected acknowledgement")
        return self.request("POST", path + "/complete")["id"]


def check_download(client, key, data):
    received = client.request("GET", "/files/" + key)
    elapsed = monotonic()
    if hashlib.sha256(received).digest() != hashlib.sha256(data).digest():
        raise RuntimeError("Download hash mismatch")
    return elapsed


def measure(root, client):
    results = {"os": platform.system(), "python": platform.python_version()}
    uploads, downloads = [], []
    size = 16
    for i in range(5):
        payload = bytes([i]) * (size * MIB)
        start = monotonic()
        key = client.upload(payload)
        uploaded = monotonic()
        downloaded = check_download(client, key, payload)
        uploads.append(round(size / (uploaded - start), 2))
        downloads.append(round(size / (downloaded - uploaded), 2))
    results["upload_MiB_s"] = uploads
    results["download_MiB_s"] = downloads
    results["median_MiB_s"] = {"upload": median(uploads), "download": median(downloads)}

    def blob_bytes():
        return sum(p.stat().st_size for p in (root / "blobs").iterdir())

    before = blob_bytes()
    duplicate = b"D" * (8 * MIB)
    keys = [client.upload(duplicate) for _ in range(4)]
    for key in keys:
        check_download(client, key, duplicate)
    stored = blob_bytes() - before
    if len(set(keys)) != 4 or stored != len(duplicate):
        raise RuntimeError("Expected four files sharing one blob")
    results["duplicate_batch_MiB"] = {"logical": 32, "stored": stored / MIB}

    payloads = [bytes([i]) * (5 * MIB) for i in range(10, 14)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        keys = list(pool.map(client.upload, payloads))
    for key, payload in zip(keys, payloads):
        check_download(client, key, payload)
    results["concurrent_uploads_verified"] = len(keys)

    peaks = {}
    for size in (8, 32):
        data = b"M" * (size * MIB)
        tracemalloc.start()
        try:
            key = client.upload(data)
            peaks[size] = round(tracemalloc.get_traced_memory()[1] / MIB, 2)
        finally:
            tracemalloc.stop()
        check_download(client, key, data)
    results["peak_traced_MiB_by_upload_MiB"] = peaks
    return results


def run():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db = root / "uploads.sqlite3"
        upgrade_database(db)
        password = uuid4().hex
        create_account(db, "benchmark", password)
        data = b"R" * (12 * MIB)
        with server(root) as port:
            client = Client(port)
            login = client.request("POST", "/login", {"username": "benchmark", "password": password})
            client.headers["Authorization"] = "Bearer " + login["access_token"]
            transfer = client.request("POST", "/transfers", {"filename": "resume.bin", "size": len(data)})
            path = "/transfers/" + transfer["id"]
            chunk = transfer["chunk_size"]
            client.request("PUT", path + "/chunks?offset=0", data[:chunk])

        with server(root) as port:
            client.port = port
            offset = client.request("GET", path)["offset"]
            if offset != chunk:
                raise RuntimeError("Incorrect restart offset")
            for start in range(offset, len(data), chunk):
                client.request("PUT", f"{path}/chunks?offset={start}", data[start:start + chunk])
            key = client.request("POST", path + "/complete")["id"]
            check_download(client, key, data)
            results = measure(root, client)
            results["restart_MiB"] = {"retained": offset / MIB, "remaining": (len(data) - offset) / MIB}
            print(json.dumps(results, indent=2))


if __name__ == "__main__":
    run()
