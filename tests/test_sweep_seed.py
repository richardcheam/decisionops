"""Verify the default fictional sweep through PostgreSQL and delivery assessment."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import uuid

import pytest


AT = datetime(2026, 11, 11, 12, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def sweep():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url
    from decisionops.store.database import database_engine
    from decisionops.store.portfolio_seed import seed

    schema = "sweep_seed_" + uuid.uuid4().hex
    admin = database_engine(url)
    with admin.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    engine = database_engine(
        make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    )
    try:
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield engine, seed(engine, AT)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
        admin.dispose()


def test_default_seed_has_twelve_cases_and_twenty_two_owned_orders(sweep):
    import sqlalchemy as sa
    from decisionops.store import schema as db
    from decisionops.store.delivery import queue
    from decisionops.store.portfolio_seed import seed

    engine, result = sweep
    assert result["exceptions"] == 12
    assert seed(engine, AT)["event"] == "already_seeded"
    with engine.connect() as connection:
        numbers = (
            connection.execute(
                sa.select(db.orders.c.display_number).order_by(db.orders.c.display_number)
            )
            .scalars()
            .all()
        )
        assert numbers == [f"#FR-{number}" for number in range(10501, 10523)]
        assert len(queue(connection, "demo-store", AT)) == 12
        assert connection.scalar(sa.select(sa.func.count()).select_from(db.customers)) == 8
        assert connection.scalar(sa.select(sa.func.count()).select_from(db.customer_orders)) == 22
        assert connection.scalar(sa.select(sa.func.count()).select_from(db.customer_reports)) == 12
        assert connection.scalar(sa.select(db.seed_versions.c.created_at)) == AT


@pytest.mark.parametrize(
    ("number", "status", "carrier", "past_promise", "available", "reason_codes"),
    [
        (10501, "eligible_to_propose", "lost", True, True, ()),
        (10502, "eligible_to_propose", "lost", True, True, ()),
        (10503, "eligible_to_propose", "lost", True, True, ()),
        (10504, "eligible_to_propose", "lost", True, True, ()),
        (10505, "needs_review", "in_transit", False, True, ("loss_not_confirmed",)),
        (10506, "needs_review", "in_transit", True, True, ("loss_not_confirmed", "overdue")),
        (10507, "ineligible", "lost", True, True, ("no_previous_compensation",)),
        (10508, "needs_review", "unknown", True, True, ("carrier_conflict",)),
        (10509, "needs_review", "lost", True, True, ("history_incomplete",)),
        (10510, "needs_review", "lost", True, True, ("partial_shipment", "split_shipment")),
        (10511, "needs_review", "unknown", True, False, ("loss_not_confirmed",)),
        (10512, "ineligible", "delivered", False, True, ("loss_confirmed", "nonreceipt")),
    ],
)
def test_sweep_case_has_expected_authoritative_evidence(
    sweep, number, status, carrier, past_promise, available, reason_codes
):
    import sqlalchemy as sa
    from decisionops.domain.read_tools import AssessmentRequest, read_assessment
    from decisionops.store import schema as db
    from decisionops.store.delivery import queue, timeline

    engine, _ = sweep
    with engine.connect() as connection:
        order = connection.execute(
            sa.select(db.orders.c.id, db.order_lines.c.variant_id)
            .join(db.order_lines)
            .where(db.orders.c.display_number == f"#FR-{number}")
        ).one()
        (case,) = [
            row for row in queue(connection, "demo-store", AT) if row["order_id"] == order.id
        ]
        assessment = read_assessment(
            connection,
            AssessmentRequest(order.id, case["shipment_id"], {order.variant_id: 1}),
            AT,
        )
        decision = assessment["decision"]
        feed_available = connection.scalar(
            sa.select(db.delivery_parcels.c.feed_available).where(
                db.delivery_parcels.c.shipment_id == case["shipment_id"]
            )
        )
        codes = (
            set(decision["blockers"])
            | set(assessment["scope_reasons"])
            | set(case["triggers"])
            | {tool["details"].get("reason") for tool in assessment["read_tools"]}
        )
        assert decision["status"] == status
        assert case["carrier_status"] == carrier
        assert (datetime.fromisoformat(case["promised_at"]) < AT) is past_promise
        assert feed_available is available
        assert set(reason_codes) <= codes
        if status == "eligible_to_propose":
            assert tuple(assessment["facts"].values()) == (True,) * 8
            events = timeline(connection, "demo-store", case["shipment_id"])
            assert {event["status"] for event in events} == (
                {"lost", "in_transit"} if number == 10504 else {"lost"}
            )


def test_sweep_loss_expires_against_the_stored_seed_clock(sweep):
    from decisionops.domain.read_tools import AssessmentRequest, read_assessment

    engine, _ = sweep
    with engine.connect() as connection:
        stale = read_assessment(
            connection,
            AssessmentRequest("LOST-1", "PARCEL-LOST-1", {"canvas-tote": 1}),
            AT + timedelta(hours=25),
        )
    assert stale["decision"]["status"] == "needs_review"
    loss = next(tool for tool in stale["read_tools"] if tool["requirement"] == "loss_confirmed")
    assert loss["details"]["reason"] == "carrier_event_stale_or_future"
