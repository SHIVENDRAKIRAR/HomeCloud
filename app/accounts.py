import argparse
import re
import sqlite3
import warnings
from contextlib import closing
from getpass import GetPassWarning, getpass
from hashlib import scrypt
from hmac import compare_digest
from pathlib import Path
from secrets import token_bytes

from app.database import upgrade_database
from app.storage import STORAGE_DIR, available_filename

USERNAME_PATTERN = re.compile(r"[a-zA-Z0-9_-]{3,32}")
PASSWORD_SCHEME = "scrypt:65536:8:2"
DUMMY_PASSWORD_HASH = f"{PASSWORD_SCHEME}${'00' * 16}${'00' * 32}"


def password_digest(password: str, salt: bytes) -> bytes:
    return scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**16,
        r=8,
        p=2,
        maxmem=128 * 1024**2,
        dklen=32,
    )


def verify_password(password: str, stored_hash: str) -> bool:
    scheme, salt_hex, digest_hex = stored_hash.split("$")
    if scheme != PASSWORD_SCHEME:
        return False
    return compare_digest(password_digest(password, bytes.fromhex(salt_hex)), bytes.fromhex(digest_hex))


def create_account(database_path: Path, username: str, password: str) -> int:
    if USERNAME_PATTERN.fullmatch(username) is None:
        raise ValueError("Use 3 to 32 letters, numbers, underscores, or hyphens for the username.")
    if not 15 <= len(password) <= 128:
        raise ValueError("Use a password between 15 and 128 characters.")

    salt = token_bytes(16)
    password_hash = f"{PASSWORD_SCHEME}${salt.hex()}${password_digest(password, salt).hex()}"

    with closing(sqlite3.connect(database_path)) as database, database:
        cursor = database.execute(
            "INSERT INTO users (username, password_hash) VALUES (?, ?) ON CONFLICT(username) DO NOTHING",
            (username.lower(), password_hash),
        )
        if cursor.rowcount == 0:
            raise ValueError("That username already exists.")
        return cursor.lastrowid


def claim_existing_files(database_path: Path, username: str) -> int:
    with closing(sqlite3.connect(database_path)) as database, database:
        database.execute("PRAGMA foreign_keys = ON")
        database.execute("BEGIN IMMEDIATE")
        account = database.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if account is None:
            raise ValueError("Create that account before claiming existing files.")

        owner_id = account[0]
        unclaimed_folders = database.execute("SELECT id, name FROM folders WHERE owner_id IS NULL").fetchall()
        for folder_id, name in unclaimed_folders:
            owned_folder = database.execute(
                "SELECT id FROM folders WHERE owner_id = ? AND name = ?", (owner_id, name)
            ).fetchone()
            if owned_folder is None:
                database.execute("UPDATE folders SET owner_id = ? WHERE id = ?", (owner_id, folder_id))
                continue

            destination_id = owned_folder[0]
            files = database.execute(
                "SELECT file_id, name FROM uploads WHERE folder_id = ? ORDER BY name", (folder_id,)
            ).fetchall()
            for file_id, filename in files:
                candidate = available_filename(database, destination_id, filename)
                database.execute(
                    "UPDATE uploads SET folder_id = ?, name = ? WHERE file_id = ?",
                    (destination_id, candidate, file_id),
                )
            database.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
        return len(unclaimed_folders)


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a local HomeCloud account.")
    parser.add_argument("username")
    parser.add_argument("--claim-existing", action="store_true", help="Assign pre-login folders to this account.")
    args = parser.parse_args()
    database_path = STORAGE_DIR / "uploads.sqlite3"

    if args.claim_existing:
        upgrade_database(database_path)
        try:
            count = claim_existing_files(database_path, args.username)
        except ValueError as error:
            parser.error(str(error))
        print(f"Assigned {count} existing folder(s) to {args.username.lower()}.")
        return

    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            password = getpass("Password: ")
            confirmation = getpass("Confirm password: ")
        except (GetPassWarning, EOFError):
            parser.error("Open this command in an interactive terminal to enter the password.")

    if password != confirmation:
        parser.error("Passwords do not match.")

    upgrade_database(database_path)
    try:
        account_id = create_account(database_path, args.username, password)
    except ValueError as error:
        parser.error(str(error))
    print(f"Created account {args.username.lower()} (ID {account_id}).")


if __name__ == "__main__":
    main()
