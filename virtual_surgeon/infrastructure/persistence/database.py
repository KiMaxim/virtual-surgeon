"""Database connection + schema migrations (Alembic), run on every start before the app touches data."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect
from sqlalchemy.orm import sessionmaker

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
BASELINE_REVISION = "0001_baseline"


class Database:
    def __init__(self, url: str) -> None:
        self.engine = create_engine(url)
        migrate(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)


def migrate(engine: Engine) -> None:
    """Bring the schema to the newest revision.

    Databases created before migrations existed (by `create_all`) already hold the baseline tables:
    they are stamped as baseline instead of being created again, so no patient data is touched.
    """
    with engine.begin() as connection:
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS_DIR))
        config.attributes["connection"] = connection
        tables = set(inspect(connection).get_table_names())
        if "alembic_version" not in tables and "patients" in tables:
            command.stamp(config, BASELINE_REVISION)
        command.upgrade(config, "head")
