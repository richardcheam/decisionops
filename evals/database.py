"""Disposable PostgreSQL schema shared by evaluation code and its tests."""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from decisionops.store.database import database_engine

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def isolated_schema(url):
    if not url:
        raise ValueError("Set COMMERCE_TEST_DATABASE_URL to a disposable PostgreSQL database")
    name = "eval_" + uuid4().hex
    admin = database_engine(url)
    engine = None
    opened = False
    try:
        with admin.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{name}"')
        opened = True
        engine = database_engine(
            make_url(url).update_query_dict({"options": "-csearch_path=" + name})
        )
        with engine.begin() as connection:
            config = Config(str(ROOT / "alembic.ini"))
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        try:
            if opened:
                with admin.begin() as connection:
                    connection.exec_driver_sql(f'DROP SCHEMA "{name}" CASCADE')
        finally:
            admin.dispose()
