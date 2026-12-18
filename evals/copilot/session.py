"""A disposable Copilot session for conversation evaluations: a fresh schema, the demo seed and the real Copilot turn code.

The model that phrases replies and proposes tools is passed in, so the same harness runs with fakes in CI and with the
production chain in the live run. Nothing here sends, approves or creates: a conversation can only do what the Copilot's own
read tools and its one-tap offers allow, and a person's press is simulated only where a spec says so.
"""

from contextlib import contextmanager
import uuid
from pathlib import Path

import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def session(url, extract=None, priced_as=None, mode="mock-specialists"):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url

    from decisionops.chat import copilot
    from decisionops.store import schema as db
    from decisionops.store.database import database_engine
    from decisionops.store.portfolio_seed import seed

    schema = "csuite_" + uuid.uuid4().hex
    admin = database_engine(url)
    engine = database_engine(
        make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    )
    with admin.begin() as c:
        c.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    try:
        config = Config(str(ROOT / "alembic.ini"))
        with engine.begin() as c:
            config.attributes["connection"] = c
            command.upgrade(config, "head")
        seed(engine)

        class Conversation:
            def __init__(self):
                from decisionops.chat.staff import create

                with engine.begin() as c:
                    self.id = create(c, "copilot-manager", "demo-store")["id"]

            def say(self, message):
                with engine.begin() as c:
                    row = dict(
                        c.execute(
                            sa.select(db.conversations).where(db.conversations.c.id == self.id)
                        )
                        .mappings()
                        .one()
                    )
                    return copilot.message(
                        c,
                        engine,
                        row,
                        message,
                        uuid.uuid4().hex,
                        role="approver",
                        mode=mode,
                        model_name=None,
                        extract=extract,
                        priced_as=priced_as,
                    )

        yield Conversation, engine
    finally:
        engine.dispose()
        with admin.begin() as c:
            c.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}_graph" CASCADE')
            c.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
