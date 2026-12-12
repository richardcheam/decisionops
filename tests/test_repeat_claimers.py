"""A customer who was compensated often recently is not auto-approved: a person decides."""

from datetime import timedelta

import pytest

import os
from pathlib import Path
import uuid

from test_commerce_sweep_seed import AT


@pytest.fixture
def sweep():
    """A fresh seeded schema per test: resolutions are audit records and cannot be deleted."""
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url

    from decisionops.store.database import database_engine
    from decisionops.store.portfolio_seed import seed

    schema = "repeat_claims_" + uuid.uuid4().hex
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


@pytest.fixture
def history(sweep):
    """Read the conditions of Camille's LOST-1 order, after adding dated compensations."""
    import sqlalchemy as sa

    from decisionops.domain.read_tools import AssessmentRequest, read_assessment
    from decisionops.store import schema as db

    engine, _ = sweep
    with engine.begin() as connection:
        order = connection.scalar(
            sa.select(db.orders.c.id).where(db.orders.c.display_number == "#FR-10501")
        )
        owner = connection.scalar(
            sa.select(db.customer_orders.c.customer_id).where(
                db.customer_orders.c.order_id == order
            )
        )
        siblings = list(
            connection.scalars(
                sa.select(db.customer_orders.c.order_id).where(
                    db.customer_orders.c.customer_id == owner,
                    db.customer_orders.c.order_id != order,
                )
            )
        )
        parcel = connection.execute(
            sa.select(db.delivery_parcels.c.shipment_id).where(
                db.delivery_parcels.c.order_id == order
            )
        ).scalar_one()
        lines = connection.execute(
            sa.select(db.order_lines.c.variant_id, db.order_lines.c.quantity).where(
                db.order_lines.c.order_id == order
            )
        ).all()
        request = AssessmentRequest(order, parcel, dict(lines))

    targets = [*siblings, order]  # each demo order has one unit: one compensation per order
    used = []

    def add(order_id, name, days_ago):
        if order_id is None:
            order_id = targets[len(used)]
            used.append(order_id)
        with engine.begin() as connection:
            variant = connection.scalar(
                sa.select(db.order_lines.c.variant_id)
                .where(db.order_lines.c.order_id == order_id)
                .limit(1)
            )
            connection.execute(
                db.resolutions.insert().values(
                    id="TEST-" + name,
                    order_id=order_id,
                    variant_id=variant,
                    quantity=1,
                    kind="replacement",
                    created_at=None if days_ago is None else AT - timedelta(days=days_ago),
                )
            )

    def read():
        with engine.begin() as connection:
            return read_assessment(connection, request, AT)

    yield add, read, siblings, engine


def record(result):
    return next(r for r in result["read_tools"] if r["requirement"] == "no_repeat_claimer")


def test_it_is_its_own_condition_and_fact(history):
    add, read, siblings, _ = history
    assert siblings, "the demo customer has other orders"
    result = read()
    assert result["facts"]["no_repeat_claimer"] is True
    assert "no_repeat_claimer" in result["facts"] and "no_previous_compensation" in result["facts"]
    assert record(result)["details"]["counted"] == 0
    assert record(result)["details"]["limit"] == 2


def test_two_compensations_in_ninety_days_mean_manual(history):
    add, read, siblings, _ = history
    add(None, "a", 10)
    assert read()["facts"]["no_repeat_claimer"] is True  # one is under the limit
    add(None, "b", 40)
    result = read()
    assert result["facts"]["no_repeat_claimer"] is False
    assert "no_repeat_claimer" in result["decision"]["blockers"]
    assert result["decision"]["status"] == "ineligible"
    assert record(result)["details"]["counted"] == 2


def test_old_compensations_do_not_count_and_undated_ones_do(history):
    add, read, siblings, _ = history
    add(None, "old1", 200)
    add(None, "old2", 91)
    assert read()["facts"]["no_repeat_claimer"] is True
    add(None, "unknown-date", None)
    assert read()["facts"]["no_repeat_claimer"] is True  # one recent-or-unknown: under the limit
    add(None, "recent", 5)
    assert read()["facts"]["no_repeat_claimer"] is False


def test_limit_and_window_come_from_the_policy_row(history):
    import sqlalchemy as sa

    from decisionops.domain.repeat_claims import within_limit
    from decisionops.store import schema as db

    add, read, siblings, engine = history
    with engine.connect() as connection:
        limit, window = connection.execute(
            sa.select(db.policies.c.repeat_claim_limit, db.policies.c.repeat_claim_window_days)
        ).first()
    assert (limit, window) == (2, 90)
    assert record(read())["details"]["window_days"] == 90
    # Policy rows are audit records, so a different limit is a new policy version. The rule
    # itself, for any limit or window:
    rows = [
        {"id": "a", "created_at": AT - timedelta(days=10)},
        {"id": "b", "created_at": AT - timedelta(days=40)},
    ]
    assert within_limit(rows, AT, 3, 90) is True
    assert within_limit(rows, AT, 2, 90) is False
    assert within_limit(rows, AT, 2, 30) is True  # only one inside 30 days
    assert within_limit(rows, AT, 1, 90) is False
    # Two rows of one operation (a replacement of two lines) are one compensation.
    same = [
        {"id": "a", "operation_id": "OP-1", "created_at": AT},
        {"id": "b", "operation_id": "OP-1", "created_at": AT},
    ]
    assert within_limit(same, AT, 2, 90) is True


def test_another_customers_compensations_do_not_count(history):
    import sqlalchemy as sa

    from decisionops.store import schema as db

    add, read, siblings, engine = history
    with engine.connect() as connection:
        strangers = list(
            connection.scalars(
                sa.select(db.customer_orders.c.order_id)
                .where(~db.customer_orders.c.order_id.in_(siblings))
                .join_from(
                    db.customer_orders, db.orders, db.orders.c.id == db.customer_orders.c.order_id
                )
                .where(db.orders.c.display_number != "#FR-10501")
                .limit(8)
            )
        )
        owner = connection.scalar(
            sa.select(db.customer_orders.c.customer_id).where(
                db.customer_orders.c.order_id == siblings[0]
            )
        )
        strangers = [
            o
            for o in strangers
            if connection.scalar(
                sa.select(db.customer_orders.c.customer_id).where(
                    db.customer_orders.c.order_id == o
                )
            )
            != owner
        ]
    add(strangers[0], "x", 1)
    add(strangers[1], "y", 2)
    assert read()["facts"]["no_repeat_claimer"] is True


def test_an_order_with_no_customer_has_no_customer_history(history):
    import sqlalchemy as sa

    from decisionops.domain.read_tools import AssessmentRequest, read_assessment
    from decisionops.store import schema as db

    add, read, siblings, engine = history
    result = read()
    assert record(result)["details"]["customer_linked"] is True
    # The count is over recorded customers: it never invents history for an unlinked order.
    with engine.connect() as connection:
        order = connection.scalar(
            sa.select(db.orders.c.id).where(
                ~db.orders.c.id.in_(sa.select(db.customer_orders.c.order_id))
            )
        )
    if order:
        variant, qty = connection.execute(
            sa.select(db.order_lines.c.variant_id, db.order_lines.c.quantity).where(
                db.order_lines.c.order_id == order
            )
        ).first()
        with engine.connect() as connection:
            result = read_assessment(
                connection, AssessmentRequest(order, "none", {variant: qty}), AT
            )
        assert record(result)["details"]["customer_linked"] is False


def test_a_proposal_signed_before_the_condition_existed_is_stale_not_an_error(history):
    """An older proposal has seven source versions: rechecking it asks for a new investigation."""
    from copy import deepcopy

    from decisionops.domain.proposals import build_proposal, check_proposal

    add, read, siblings, engine = history
    current = read()
    old = build_proposal(current)
    old["source_versions"].pop("no_repeat_claimer")
    result = check_proposal(deepcopy(old), current)
    assert result["status"] == "requires_reinvestigation"
    assert "no_repeat_claimer" in result["changed_requirements"]
    assert result["execution_authorized"] is False


def test_a_resolution_with_an_operation_is_dated_by_the_operation(history):
    """Rows made before the migration carry no created_at: the operation's time dates them."""
    from decisionops.domain.repeat_claims import dated, within_limit

    far = AT - timedelta(days=300)
    rows = dated(
        [
            {"id": "a", "operation_id": "OP-1", "created_at": None},
            {"id": "b", "operation_id": "OP-2", "created_at": None},
            {"id": "c", "operation_id": None, "created_at": None},
        ],
        {"OP-1": far, "OP-2": AT - timedelta(days=5)},
    )
    assert [r["created_at"] for r in rows] == [far, AT - timedelta(days=5), None]
    # OP-1 is old, OP-2 is recent, the undated one counts as recent.
    assert within_limit(rows, AT, 3, 90) is True
    assert within_limit(rows, AT, 2, 90) is False


def test_migration_0032_keeps_existing_policies_and_needs_no_update_of_audit_rows():
    """Upgrade a populated 0031 schema: policies get the defaults, no audit row is touched."""
    from alembic import command
    from alembic.config import Config
    import sqlalchemy as sa
    from sqlalchemy.engine import make_url

    from decisionops.store.database import database_engine

    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    schema = "mig_repeat_" + uuid.uuid4().hex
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
            command.upgrade(config, "0031")
            connection.exec_driver_sql(
                "INSERT INTO policy_versions (id, store_id, version, allow_confirmed_loss, "
                "max_units, carrier_max_age_seconds) VALUES ('P1', 's', 1, true, 5, 86400)"
            )
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0032")
        with engine.connect() as connection:
            row = connection.execute(
                sa.text("SELECT repeat_claim_limit, repeat_claim_window_days FROM policy_versions")
            ).one()
            assert tuple(row) == (2, 90)
            assert connection.scalar(sa.text("SELECT count(*) FROM resolutions")) == 0
            connection.execute(sa.text("SELECT created_at FROM resolutions LIMIT 1"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "0031")
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
        admin.dispose()


def unlink(connection, order_id):
    """Make an order a guest order. Test-only: ordinary constraints and triggers are bypassed."""
    from decisionops.store import schema as db

    connection.exec_driver_sql("SET LOCAL session_replication_role = replica")
    connection.execute(db.customer_orders.delete().where(db.customer_orders.c.order_id == order_id))


@pytest.fixture
def guest(history):
    """FR-10501 as a guest order: no account link, a contact email, siblings by email/address."""
    import sqlalchemy as sa

    from decisionops.store import schema as db

    add, read, siblings, engine = history
    with engine.begin() as connection:
        order = connection.scalar(
            sa.select(db.orders.c.id).where(db.orders.c.display_number == "#FR-10501")
        )
        unlink(connection, order)
        connection.execute(
            db.orders.update()
            .where(db.orders.c.id == order)
            .values(contact_email="Camille.M+shop@Example.com")
        )
    return add, read, siblings, engine, order


def test_guest_history_is_matched_by_normalised_email(guest):
    from decisionops.store import schema as db

    add, read, siblings, engine, order = guest
    assert record(read())["details"]["identity"] == "guest"
    with engine.begin() as connection:  # two other guest orders, same person, written differently
        for sibling, email in zip(
            siblings[:2], ("camille.m@EXAMPLE.com", " camille.m+x@example.com ")
        ):
            unlink(connection, sibling)
            connection.execute(
                db.orders.update().where(db.orders.c.id == sibling).values(contact_email=email)
            )
    add(siblings[0], "g1", 10)
    assert read()["facts"]["no_repeat_claimer"] is True
    add(siblings[1], "g2", 20)
    result = read()
    assert result["facts"]["no_repeat_claimer"] is False
    assert record(result)["details"]["counted"] == 2


def test_guest_history_is_matched_by_delivery_address(guest):
    from decisionops.store import schema as db

    add, read, siblings, engine, order = guest
    with engine.begin() as connection:
        connection.execute(
            db.orders.update().where(db.orders.c.id == order).values(contact_email=None)
        )
        for sibling in siblings[:2]:
            unlink(connection, sibling)
        for who, text in zip(
            (order, *siblings[:2]), ("9 rue des Lilas", "9, Rue des Lilas 93200", "9 r. des lilas")
        ):
            connection.execute(
                db.delivery_parcels.update()
                .where(db.delivery_parcels.c.order_id == who)
                .values(delivery_address=text, city="Saint-Denis")
            )
    add(siblings[0], "a1", 3)
    add(siblings[1], "a2", 4)
    result = read()
    assert record(result)["details"]["identity"] == "guest"
    assert result["facts"]["no_repeat_claimer"] is False


def test_an_unknown_guest_is_unknown_and_the_policy_never_approves_it(guest):
    from decisionops.domain.approval_policy import evaluate
    from decisionops.domain.eligibility import REQUIREMENTS
    from decisionops.store import schema as db

    add, read, siblings, engine, order = guest
    with engine.begin() as connection:
        connection.execute(
            db.orders.update().where(db.orders.c.id == order).values(contact_email="not an email")
        )
        connection.execute(
            db.delivery_parcels.update()
            .where(db.delivery_parcels.c.order_id == order)
            .values(delivery_address=None)
        )
    result = read()
    assert record(result)["details"]["identity"] == "unknown"
    assert result["facts"]["no_repeat_claimer"] is None
    assert "no_repeat_claimer" in result["decision"]["unknowns"]
    assert result["decision"]["status"] != "eligible_to_propose"
    facts = {**dict.fromkeys(REQUIREMENTS, True), "no_repeat_claimer": None}
    policy = {"mode": "on", "actions": ["replace", "refund"], "limit_minor": 3000}
    verdict = evaluate(
        policy,
        claim_type="not_received",
        action="replace",
        facts=facts,
        amount_minor=2900,
        currency="EUR",
        conflict=False,
        model_only=False,
    )
    assert verdict["decision"] == "manual"


def test_email_and_address_normalisation_rules():
    from decisionops.domain.address_check import address_key
    from decisionops.domain.repeat_claims import normalise_email

    assert normalise_email("A.B+x@Gmail.com") == "ab@gmail.com"
    assert normalise_email("a.b@corp.fr") == "a.b@corp.fr"
    assert normalise_email("nonsense") is None and normalise_email(None) is None
    assert address_key("9 Rue des Lilas, 93200", "Saint-Denis") == address_key(
        "9 r. des lilas", None
    )
    assert address_key("Reception desk") is None
