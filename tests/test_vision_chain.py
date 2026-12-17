"""The photo reader's chain (Pixtral, then a second Bedrock vision model, then the retrying state), with fake models only."""

import os
from pathlib import Path
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from decisionops.agents import image_reading, observability
from decisionops.agents.graph import graph_schema
from decisionops.chat.cards import conflict_card
from decisionops.domain.cases import clock
from decisionops.llm.vision_chain import VisionChain
from decisionops.store import schema as db
from decisionops.store.database import database_engine
from decisionops.store.delivery import scan
from decisionops.store.portfolio_seed import seed

FIRST, SECOND = "eu.mistral.pixtral-large-2502-v1:0", "eu.amazon.nova-lite-v1:0"
ARGS = ("instruction", {}, b"png", {})


class Fake:
    def __init__(self, model, answer=None, error=None, last_failure=None):
        self.model, self.answer, self.error, self.last_failure = model, answer, error, last_failure
        self.calls = 0

    def extract_image_json(self, *args, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return self.answer


GOOD = {"findings": []}


def test_the_first_model_reads_and_the_second_is_not_asked():
    first, second = Fake(FIRST, GOOD), Fake(SECOND, GOOD)
    chain = VisionChain([first, second])
    assert chain.extract_image_json(*ARGS) == GOOD
    assert (chain.model, chain.answered, chain.failed) == (FIRST, FIRST, ())
    assert second.calls == 0


@pytest.mark.parametrize(
    "error",
    [
        ValueError("Bedrock unavailable"),  # throttled, down or refused by the ledger
        TimeoutError("Model provider request exceeded the deadline"),
        ValueError("Model did not return a JSON object"),  # a reply that does not parse
    ],
)
def test_a_failure_moves_the_photo_to_the_second_model(error):
    first, second = Fake(FIRST, error=error), Fake(SECOND, GOOD)
    chain = VisionChain([first, second])
    assert chain.extract_image_json(*ARGS) == GOOD
    assert (chain.model, chain.failed) == (SECOND, (FIRST,))
    assert (first.calls, second.calls) == (1, 1)


@pytest.mark.parametrize(
    "wrong", [{"findings": "none"}, {"findings": [], "action": "approve"}, ["findings"], None]
)
def test_a_wrong_shaped_answer_counts_as_a_failure(wrong):
    chain = VisionChain([Fake(FIRST, wrong), Fake(SECOND, GOOD)])
    assert chain.extract_image_json(*ARGS) == GOOD
    assert chain.model == SECOND and chain.failed == (FIRST,)


def test_every_model_failing_raises_so_the_photo_waits_to_retry():
    chain = VisionChain(
        [
            Fake(
                FIRST,
                error=ValueError("Bedrock unavailable"),
                last_failure=("throttling", "ThrottlingException"),
            ),
            Fake(
                SECOND,
                error=ValueError("Bedrock unavailable"),
                last_failure=("timeout", "ReadTimeoutError"),
            ),
        ]
    )
    with pytest.raises(ValueError, match="Bedrock unavailable"):
        chain.extract_image_json(*ARGS)
    assert chain.answered is None and chain.failed == (FIRST, SECOND)
    assert chain.model == FIRST  # nothing read it: the first model's name, never the fallback's
    assert chain.last_failure == ("timeout", "ReadTimeoutError")
    # The next call starts clean.
    chain.models[0].error = None
    chain.models[0].answer = GOOD
    chain.extract_image_json(*ARGS)
    assert chain.failed == () and chain.last_failure is None


def test_a_chain_needs_a_model():
    with pytest.raises(ValueError):
        VisionChain([])


def test_the_second_model_is_configured_and_priced():
    from decisionops.llm.spend import model_catalog

    catalog = model_catalog(Path(__file__).resolve().parents[1] / "config/model_costs.toml")
    selection = catalog["selection"]
    assert selection["vision"] == FIRST and selection["vision_fallback"] == SECOND
    assert SECOND in catalog["models"]  # the gateway only allows models listed with a price


class Tracer:
    enabled = True

    def __init__(self):
        self.records = []

    def emit(self, trace_id, event, **fields):
        self.records.append((event, fields))


def test_the_trace_says_which_model_read_the_photo(monkeypatch):
    tracer = Tracer()
    monkeypatch.setattr(observability, "configured_tracer", lambda: tracer)
    chain = VisionChain([Fake(FIRST, error=ValueError("Bedrock unavailable")), Fake(SECOND, GOOD)])
    details = {}
    with observability.traced_turn("Photo reading", case_id="CASE-1", details=details):
        chain.extract_image_json(*ARGS)
        details.update(image_reading.reader_details(chain))
    stop = [fields for event, fields in tracer.records if event == "stop"][0]
    assert stop["output"]["read_by"] == SECOND and stop["output"]["failed_before"] == [FIRST]
    assert stop["output"]["outcome"] == "done"
    # One model, no failure: nothing extra in the trace.
    assert image_reading.reader_details(Fake(FIRST, GOOD)) == {}


@pytest.fixture
def engine():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    schema = "vision_chain_" + uuid.uuid4().hex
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


def reading(case_id_findings):
    return {
        "findings": [
            {
                "field": "address_text",
                "value": "9 Rue des Lilas, 93200 Saint-Denis",
                "confidence": 0.9,
                "region": {"left": 0.1, "top": 0.1, "right": 0.9, "bottom": 0.9},
            }
        ]
    }


def label_findings(engine, case_id):
    with engine.connect() as connection:
        card = conflict_card(connection, case_id)
    return [f for f in card["findings"] if f["source"] == "Customer photo (parcel label)"]


def test_the_evidence_card_names_the_fallback_model_and_the_waiting_state_follows_a_double_failure(
    engine,
):
    seed(engine, recording=True)
    with engine.connect() as connection:
        cases = {row["order_id"]: row for row in scan(connection, "demo-store", clock(connection))}
    case_id = cases["SWEEP-CONFLICT"]["case_id"]
    image_reading._failed.clear()

    # Both models fail: the card says it is retrying, and nothing is stored as read.
    both_down = VisionChain(
        [
            Fake(FIRST, error=ValueError("Bedrock unavailable")),
            Fake(SECOND, error=ValueError("Bedrock unavailable")),
        ]
    )
    assert image_reading.read_pending(engine, "demo-store", both_down, limit=10) == []
    assert [f["label"] for f in label_findings(engine, case_id)] == ["retrying"]

    # Pixtral is still down but Nova Lite answers: the reading is stored, the card says who read it.
    image_reading._failed.clear()
    nova_reads = VisionChain(
        [Fake(FIRST, error=ValueError("Bedrock unavailable")), Fake(SECOND, reading(None))]
    )
    assert image_reading.read_pending(engine, "demo-store", nova_reads, limit=10)
    found = [f for f in label_findings(engine, case_id) if f["label"] == "model-read"]
    assert found and all(f["model_id"] == SECOND and f["fell_back_from"] == [FIRST] for f in found)
    # The comparison with the order's address is code, not a model reading: it carries no model name.
    assert all(
        "model_id" not in f for f in label_findings(engine, case_id) if f["label"] != "model-read"
    )
    with engine.connect() as connection:
        stored = connection.scalar(
            sa.select(db.visual_evidence.c.result).where(db.visual_evidence.c.case_id == case_id)
        )
    assert stored["fell_back_from"] == [FIRST]
    assert {f["model_id"] for f in stored["findings"]} == {SECOND}  # never mislabelled as Pixtral
    image_reading._failed.clear()


def test_a_normal_reading_by_the_first_model_carries_no_fallback_mark(engine):
    seed(engine, recording=True)
    with engine.connect() as connection:
        cases = {row["order_id"]: row for row in scan(connection, "demo-store", clock(connection))}
    case_id = cases["SWEEP-CONFLICT"]["case_id"]
    image_reading._failed.clear()
    second = Fake(SECOND, error=AssertionError("not asked"))
    assert image_reading.read_pending(
        engine, "demo-store", VisionChain([Fake(FIRST, reading(None)), second]), limit=10
    )
    found = [f for f in label_findings(engine, case_id) if f["label"] == "model-read"]
    assert found and second.calls == 0
    assert all(
        "fell_back_from" not in f and "model_id" not in f for f in label_findings(engine, case_id)
    )
    image_reading._failed.clear()
