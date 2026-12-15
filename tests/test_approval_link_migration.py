"""Migration 0039 widens the approval-link kind check; its downgrade is safe to run on a live schema."""

import os
from pathlib import Path
import uuid

import pytest


def test_0039_allows_confirm_links_and_downgrades_by_dropping_only_them():
    from alembic import command
    from alembic.config import Config
    import sqlalchemy as sa
    from sqlalchemy.engine import make_url

    from decisionops.store.database import database_engine

    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    schema = "mig_links_" + uuid.uuid4().hex
    admin = database_engine(url)
    with admin.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    engine = database_engine(
        make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    )

    def constraint(connection):
        return connection.scalar(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'commerce_approval_links'::regclass AND contype = 'c'"
            )
        )

    def insert(connection, identifier, kind):
        connection.execute(
            sa.text(
                "INSERT INTO commerce_approval_links (id, store_id, case_id, kind, content_hash, "
                "created_by, created_at, expires_at) VALUES (:id, 's', 'CASE-X', :kind, 'h', 'x', "
                "now(), now() + interval '1 hour')"
            ),
            {"id": identifier, "kind": kind},
        )

    try:
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0038")
        with engine.connect() as connection:
            assert "confirm" not in constraint(connection)
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0039")
        with engine.begin() as connection:
            assert "confirm" in constraint(connection)
            # The foreign key to the case is not what this test is about.
            connection.exec_driver_sql("SET LOCAL session_replication_role = replica")
            insert(connection, "L-proposal", "proposal")
            insert(connection, "L-confirm", "confirm")
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "0038")
        with engine.connect() as connection:
            assert "confirm" not in constraint(connection)
            assert connection.scalars(
                sa.text("SELECT id FROM commerce_approval_links ORDER BY id")
            ).all() == ["L-proposal"]
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")  # and back up again
        with engine.connect() as connection:
            assert "confirm" in constraint(connection)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
        admin.dispose()
