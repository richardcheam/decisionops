"""A photo read that is waiting to retry says so on the evidence card instead of "not read yet"."""

import os
from pathlib import Path
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from decisionops.agents import image_reading
from decisionops.agents.graph import graph_schema
from decisionops.chat.cards import conflict_card
from decisionops.domain.cases import clock
from decisionops.store import schema as db
from decisionops.store.database import database_engine
from decisionops.store.delivery import scan
from decisionops.store.portfolio_seed import seed

RETRYING = "Reading the photo, retrying (model busy)"
UNREAD = "not read yet, please look at it"


@pytest.fixture
def engine():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    schema = "photo_retry_" + uuid.uuid4().hex
    admin = database_engine(url)
    engine = database_engine(
        make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    )
    with admin.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    try:
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            for name in (graph_schema(schema), schema):
                connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
        admin.dispose()


class Busy:
    model = "fake-vision"

    def extract_image_json(self, instruction, features, image, schema):
        raise ValueError("Bedrock unavailable")


class Reads:
    model = "fake-vision"

    def extract_image_json(self, instruction, features, image, schema):
        fields = [
            f["properties"]["field"]["const"]
            for f in schema["properties"]["findings"]["items"]["oneOf"]
        ]
        return {
            "findings": [
                {
                    "field": field,
                    "value": "9 Rue des Lilas, 93200 Saint-Denis"
                    if field == "address_text"
                    else True,
                    "confidence": 0.9,
                    "region": {"left": 0.1, "top": 0.1, "right": 0.9, "bottom": 0.9},
                }
                for field in fields
            ]
        }


def photo_values(engine, case_id):
    with engine.connect() as connection:
        card = conflict_card(connection, case_id)
    return {
        f["source"]: (f["value"], f["label"]) for f in card["findings"] if f["field"] == "Photo"
    }


def test_a_waiting_retry_is_shown_once_and_replaced_by_the_reading(engine):
    seed(engine, recording=True)
    with engine.connect() as connection:
        cases = {row["order_id"]: row for row in scan(connection, "demo-store", clock(connection))}
    case_id = cases["SWEEP-CONFLICT"]["case_id"]
    image_reading._failed.clear()

    # Before any attempt the photo is simply not read yet.
    assert photo_values(engine, case_id)["Customer photo (parcel label)"] == (UNREAD, "unread")

    # The vision model is busy: the read fails and waits for its retry.
    assert image_reading.read_pending(engine, "demo-store", Busy(), limit=10) == []
    assert photo_values(engine, case_id)["Customer photo (parcel label)"] == (RETRYING, "retrying")

    # Another failed attempt does not add another event.
    image_reading._failed.clear()
    assert image_reading.read_pending(engine, "demo-store", Busy(), limit=10) == []
    with engine.connect() as connection:
        events = connection.scalar(
            sa.select(sa.func.count()).where(
                db.case_events.c.case_id == case_id, db.case_events.c.kind == "photo_read_retrying"
            )
        )
        before = connection.execute(
            sa.select(db.cases.c.status, db.cases.c.generation).where(db.cases.c.id == case_id)
        ).one()
    assert events == 1

    # The retry works: the card shows the reading, not the waiting text.
    image_reading._failed.clear()
    assert image_reading.read_pending(engine, "demo-store", Reads(), limit=10)
    assert "Customer photo (parcel label)" not in photo_values(engine, case_id)
    with engine.connect() as connection:
        after = connection.execute(
            sa.select(db.cases.c.status, db.cases.c.generation).where(db.cases.c.id == case_id)
        ).one()
    assert after == before  # a reading never changes the case
    image_reading._failed.clear()
