import sqlite3
from contextlib import closing
from hashlib import sha256
from hmac import compare_digest, digest
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from time import time

from app.accounts import DUMMY_PASSWORD_HASH, verify_password

SESSION_LIFETIME_SECONDS = 8 * 60 * 60
playback_key = token_bytes(32)


def token_digest(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def playback_ticket(file_id: str, session_hash: str) -> str:
    signature = digest(playback_key, f"{file_id}:{session_hash}".encode(), "sha256").hex()
    return f"{session_hash}.{signature}"


def playback_owner(database_path: Path, file_id: str, ticket: str) -> int | None:
    if len(ticket) != 129:
        return None
    session_hash, _, _ = ticket.partition(".")
    if not compare_digest(ticket.encode(), playback_ticket(file_id, session_hash).encode()):
        return None
    return session_owner(database_path, session_hash)


def open_session(database_path: Path, username: str, password: str) -> str | None:
    with closing(sqlite3.connect(database_path)) as database:
        user = database.execute(
            "SELECT id, password_hash FROM users WHERE username = ?", (username,)
        ).fetchone()

    valid_password = verify_password(password, user[1] if user else DUMMY_PASSWORD_HASH)
    if user is None or not valid_password:
        return None

    token = token_urlsafe(32)
    now = int(time())
    with closing(sqlite3.connect(database_path)) as database, database:
        database.execute("PRAGMA foreign_keys = ON")
        database.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        database.execute(
            "INSERT INTO folders (owner_id, name) VALUES (?, '/') ON CONFLICT(owner_id, name) DO NOTHING",
            (user[0],),
        )
        database.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (token_digest(token), user[0], now + SESSION_LIFETIME_SECONDS),
        )
    return token


def session_owner(database_path: Path, token_hash: str) -> int | None:
    with closing(sqlite3.connect(database_path)) as database:
        session = database.execute(
            "SELECT user_id FROM sessions WHERE token_hash = ? AND expires_at > ?",
            (token_hash, int(time())),
        ).fetchone()
    return session[0] if session else None


def close_session(database_path: Path, token_hash: str) -> None:
    with closing(sqlite3.connect(database_path)) as database, database:
        database.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
