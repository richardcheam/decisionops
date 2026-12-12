"""Brakes: caps pause automatic approval (On to Shadow), audited, notified, never raised."""

import os
from datetime import timedelta
from pathlib import Path
import threading
import uuid

import pytest
import sqlalchemy as sa

from test_commerce_sweep_seed import AT

STORE = "demo-store"
ORDERS = (  # sweep cases of three different customers, each one eligible unit
    ("LOST-1", "canvas-tote"),
    ("LOST-3", "leather-pouch"),
    ("LOST-4", "canvas-tote"),
)  # all within the 30 euro automatic limit; the shirt of LOST-2 is not


@pytest.fixture
def shop():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url

    from decisionops.store.database import database_engine
    from decisionops.store.delivery_seed import seed

    schema = "brakes_" + uuid.uuid4().hex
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
        seed(engine, AT, sweep=True)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
        admin.dispose()


def turn_on(engine, **caps):
    from decisionops.store.approval_settings import DEFAULT_RULES, save

    with engine.begin() as c:
        shadow = save(c, STORE, "manager", "shadow", DEFAULT_RULES, 0)
        return save(
            c,
            STORE,
            "manager",
            "on",
            {**DEFAULT_RULES, **caps},
            shadow["version"],
            override_reason="test: no shadow history",
        )


def proposals(engine, names):
    """Open and investigate the cases, leaving each awaiting review."""
    from decisionops.domain.cases import investigate_case, open_case
    from decisionops.domain.read_tools import AssessmentRequest

    ids = []
    with engine.begin() as c:
        for name, item in names:
            case = open_case(c, AssessmentRequest(name, f"PARCEL-{name}", {item: 1}), AT)
            case = investigate_case(c, case["id"], AT)
            assert case["status"] == "awaiting_review", (name, case["status"])
            ids.append(case["id"])
    return ids


def step(engine, now=AT):
    from decisionops.store.approval_automation import advance

    with engine.begin() as c:
        return advance(c, STORE, now)


def versions(engine):
    from decisionops.store.approval_settings import current

    with engine.connect() as c:
        return current(c, STORE)


def test_default_caps_are_stored_and_old_versions_get_them(shop):
    from decisionops.domain.brakes import BRAKE_DEFAULTS

    policy = turn_on(shop)
    assert {k: policy["rules"][k] for k in BRAKE_DEFAULTS} == BRAKE_DEFAULTS


def test_a_daily_count_cap_pauses_to_shadow_audits_and_notifies_the_approver(shop):
    from decisionops.store import approval_brakes

    on = turn_on(shop, daily_count=1, customer_daily_count=5)
    proposals(shop, ORDERS[:2])
    assert step(shop)["decision"] == "approve"  # the first one is within the cap
    second = step(shop)  # the second would exceed it: pause, and this case goes to a person
    assert second["decision"] == "manual" and second["reason"] == "brake_daily_count"
    paused = versions(shop)
    assert paused["mode"] == "shadow" and paused["version"] == on["version"] + 1
    assert paused["actor"].startswith("system:brake:daily_count")
    assert paused["activation"]["brake"]["reason"] == "daily_count"
    with shop.connect() as c:
        notice = approval_brakes.notices(c, STORE)[0]
        events = c.execute(
            sa.text("SELECT details FROM commerce_case_events WHERE kind='policy_paused'")
        ).all()
    assert notice["kind"] == "approval_policy_paused" and notice["recipient"] == "manager"
    assert notice["details"]["reason"] == "daily_count"
    assert len(events) == 1 and events[0][0]["actor"] == "system:brake:daily_count"
    # No further automatic approval while it is in Shadow.
    assert step(shop) is None or step(shop).get("decision") != "approve"


def test_a_total_value_cap_and_a_customer_cap_each_pause(shop):
    turn_on(shop, daily_total_minor=3000)  # each canvas tote costs 2900
    proposals(shop, ORDERS[:2])
    assert step(shop)["decision"] == "approve"
    assert step(shop)["reason"] == "brake_daily_total"
    assert versions(shop)["actor"] == "system:brake:daily_total"


def test_the_customer_cap_pauses_for_the_same_customer(shop):
    with shop.begin() as c:  # two eligible guest orders, one person (same email, written twice)
        c.exec_driver_sql(
            "UPDATE orders SET contact_email='Same.Person+a@Example.com' WHERE id='LOST-1'"
        )
        c.exec_driver_sql(
            "UPDATE orders SET contact_email='same.person@example.com' WHERE id='LOST-3'"
        )
    turn_on(shop, customer_daily_count=1)
    proposals(shop, ORDERS[:2])
    assert step(shop)["decision"] == "approve"
    assert step(shop)["reason"] == "brake_customer_cap"
    assert versions(shop)["actor"] == "system:brake:customer_cap"


def test_the_customer_cap_counts_one_customer_not_everyone(shop):
    turn_on(shop, customer_daily_count=1)
    proposals(shop, (ORDERS[0], ORDERS[2]))  # two different customers
    assert step(shop)["decision"] == "approve"
    assert step(shop)["decision"] == "approve"  # a different customer is not capped
    assert versions(shop)["mode"] == "on"


def test_staff_undoing_automatic_approvals_pauses_it(shop):
    from decisionops.store.approval_automation import cancel_approval

    turn_on(shop, undo_pause_threshold=1, customer_daily_count=5)
    proposals(shop, ORDERS)
    assert step(shop)["decision"] == "approve"
    with shop.begin() as c:
        approved = c.scalar(
            sa.text("SELECT case_id FROM commerce_policy_confirmations WHERE status='pending'")
        )
        cancel_approval(
            c, STORE, approved, "investigator", now=AT, override_code="customer_context"
        )
    result = step(shop)
    assert result["reason"] == "brake_staff_undo_rate"
    assert versions(shop)["actor"] == "system:brake:staff_undo_rate"


def test_a_pause_is_never_raised_by_the_system_only_a_manager_raises_it(shop):
    from decisionops.store.approval_settings import DEFAULT_RULES, save

    turn_on(shop, daily_count=1)
    proposals(shop, ORDERS[:2])
    step(shop)
    step(shop)
    paused = versions(shop)
    assert paused["mode"] == "shadow"
    with shop.begin() as c, pytest.raises(ValueError):
        save(c, STORE, "system:brake:daily_count", "on", DEFAULT_RULES, paused["version"])
    for _ in range(4):  # the worker keeps running: the mode only ever moves down by itself
        step(shop, AT + timedelta(hours=1))
    assert versions(shop)["mode"] == "shadow"
    # A manager can switch it back on, audited as the manager.
    with shop.begin() as c:
        back = save(
            c, STORE, "manager", "on", DEFAULT_RULES, paused["version"], override_reason="reviewed"
        )
    assert back["mode"] == "on" and back["actor"] == "manager"


def test_two_workers_cannot_both_slip_under_a_cap(shop):
    from decisionops.store.approval_automation import advance

    turn_on(shop, daily_count=1, customer_daily_count=5)
    proposals(shop, ORDERS[:2])
    results, barrier = [], threading.Barrier(2)

    def worker():
        barrier.wait()
        # The worker's transactions are READ COMMITTED, so the lock holder's ledger row is visible.
        with shop.connect().execution_options(isolation_level="READ COMMITTED") as c, c.begin():
            results.append(advance(c, STORE, AT))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    decisions = sorted(r["decision"] for r in results if r)
    assert decisions == ["approve", "manual"]
    with shop.connect() as c:
        approved = c.scalar(sa.text("SELECT count(*) FROM commerce_policy_approval_ledger"))
    assert approved == 1


def test_a_recheck_replaces_an_approval_instead_of_counting_twice(shop):
    from decisionops.domain.cases import investigate_case

    turn_on(shop, daily_count=1, customer_daily_count=1)
    (case,) = proposals(shop, ORDERS[:1])
    assert step(shop)["decision"] == "approve"
    with shop.begin() as c:
        investigate_case(c, case, AT)
    assert step(shop)["decision"] == "approve"
    assert versions(shop)["mode"] == "on"
    with shop.connect() as c:
        rows = c.execute(
            sa.text("SELECT status FROM commerce_policy_approval_ledger ORDER BY created_at")
        ).all()
    assert sorted(r[0] for r in rows) == ["active", "cancelled"]
