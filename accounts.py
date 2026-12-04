import argparse
import re
import sqlite3
import warnings
from contextlib import closing
from getpass import GetPassWarning, getpass
from hashlib import scrypt
from pathlib import Path
from secrets import token_bytes

from database import upgrade_database
from storage import STORAGE_DIR

USERNAME_PATTERN = re.compile(r"[a-zA-Z0-9_-]{3,32}")


def create_account(database_path: Path, username: str, password: str) -> int:
    if USERNAME_PATTERN.fullmatch(username) is None:
        raise ValueError("Use 3 to 32 letters, numbers, underscores, or hyphens for the username.")
    if not 15 <= len(password) <= 128:
        raise ValueError("Use a password between 15 and 128 characters.")

    salt = token_bytes(16)
    digest = scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**16,
        r=8,
        p=2,
        maxmem=128 * 1024**2,
        dklen=32,
    )
    password_hash = f"scrypt:65536:8:2${salt.hex()}${digest.hex()}"

    with closing(sqlite3.connect(database_path)) as database, database:
        cursor = database.execute(
            "INSERT INTO users (username, password_hash) VALUES (?, ?) ON CONFLICT(username) DO NOTHING",
            (username.lower(), password_hash),
        )
        if cursor.rowcount == 0:
            raise ValueError("That username already exists.")
        return cursor.lastrowid


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a local HomeCloud account.")
    parser.add_argument("username")
    args = parser.parse_args()

    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            password = getpass("Password: ")
            confirmation = getpass("Confirm password: ")
        except (GetPassWarning, EOFError):
            parser.error("Open this command in an interactive terminal to enter the password.")

    if password != confirmation:
        parser.error("Passwords do not match.")

    database_path = STORAGE_DIR / "uploads.sqlite3"
    upgrade_database(database_path)
    try:
        account_id = create_account(database_path, args.username, password)
    except ValueError as error:
        parser.error(str(error))
    print(f"Created account {args.username.lower()} (ID {account_id}).")


if __name__ == "__main__":
    main()
