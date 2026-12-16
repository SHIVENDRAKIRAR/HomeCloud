from pathlib import Path

from alembic import context
from sqlalchemy import URL, create_engine
from sqlalchemy.pool import NullPool

from app.storage import STORAGE_DIR

database_argument = context.config.attributes.get("database_path")
if database_argument is None:
    database_argument = context.get_x_argument(as_dictionary=True).get("db")
database_path = Path(database_argument) if database_argument else STORAGE_DIR / "uploads.sqlite3"
database_path.parent.mkdir(parents=True, exist_ok=True)
engine = create_engine(URL.create("sqlite", database=str(database_path)), poolclass=NullPool)

# Include SQLite schema changes and the migration version in the same transaction.
with engine.begin() as connection:
    connection.exec_driver_sql("PRAGMA foreign_keys = ON")
    connection.exec_driver_sql("BEGIN IMMEDIATE")
    context.configure(connection=connection, transactional_ddl=True)
    context.run_migrations()
