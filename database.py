from pathlib import Path

from alembic import command
from alembic.config import Config


def upgrade_database(database_path: Path) -> None:
    config_path = Path(__file__).with_name("alembic.ini")
    config = Config(str(config_path))
    config.attributes["database_path"] = database_path
    command.upgrade(config, "head")
