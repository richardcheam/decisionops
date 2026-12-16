"""Authenticated batch reservation, scoped progress, and the twelve-case split."""

from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import os
import uuid

import pytest


@pytest.fixture
def batch_app():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy.engine import make_url

    from decisionops.agents.graph import graph_schema
    from decisionops.api.app import create_app
    from decisionops.store.database import database_engine
    from decisionops.store.portfolio_seed import seed

    schema = "sweep_batch_" + uuid.uuid4().hex
    admin = database_engine(url)
    engine = database_engine(
        make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    )
    with admin.begin() as c:
        c.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    try:
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with engine.begin() as c:
            config.attributes["connection"] = c
            command.upgrade(config, "head")
        seed(engine)

        def client(store):
            return TestClient(
                create_app(
                    engine,
                    username="batch-manager",
                    password="fictional-manager-only",
                    store_id=store,
                    staff_accounts={"batch-staff": {"password": PASSWORD, "role": "staff"}},
                    staff_investigation_mode="mock-specialists",
                )
            )

        with client("demo-store") as api, client("separate-store") as other:
            yield engine, api, other
    finally:
        engine.dispose()
        with admin.begin() as c:
            for name in (graph_schema(schema), schema):
                c.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
        admin.dispose()


PASSWORD = "fictional-batch-staff"
AUTH = {"Authorization": "Basic " + b64encode(f"batch-staff:{PASSWORD}".encode()).decode()}
START = "/api/cases/investigate-batch"


def ids_for(engine):
    import sqlalchemy as sa
    from decisionops.store import schema as db

    with engine.connect() as c:
        return c.scalars(
            sa.select(db.cases.c.id).join(db.orders).order_by(db.orders.c.display_number)
        ).all()


def test_start_limits_parallel_admission_and_replays_the_same_request(batch_app):
    from decisionops.agents.investigation_worker import work_once
    import sqlalchemy as sa
    from decisionops.store import schema as db

    engine, api, other = batch_app
    cases = ids_for(engine)
    body = {"case_ids": cases, "request_id": "batch-retry"}
    with ThreadPoolExecutor(4) as executor:
        futures = [executor.submit(api.post, START, json=body, headers=AUTH) for _ in range(4)]
        responses = [future.result(timeout=15) for future in futures]
    assert [r.status_code for r in responses] == [202] * 4
    started, *replays = [r.json() for r in responses]
    assert all(r == started for r in replays)
    assert sum("run_id" in row for row in started["entries"]) == 3
    assert sum(row.get("pending", False) for row in started["entries"]) == 9
    path = "/api/investigation-batches/" + started["batch_id"]
    assert other.get(path, headers=AUTH).status_code == 404
    assert other.post(START, json=body, headers=AUTH).status_code == 404
    assert api.get(path).status_code == 401
    assert api.post(START, json=body).status_code == 401
    assert api.post(START, json={**body, "case_ids": cases[:1]}, headers=AUTH).status_code == 409

    duplicate = api.post(
        START, json={"case_ids": cases, "request_id": "overlap"}, headers=AUTH
    ).json()
    assert all("skip" in entry for entry in duplicate["entries"])
    work_once(engine)
    work_once(engine)
    board = api.get(path, headers=AUTH).json()
    assert sum(row["state"] == "queued" for row in board["rows"]) == 8
    with engine.connect() as c:
        assert (
            c.scalar(
                sa.select(sa.func.count())
                .select_from(db.adaptive_runs)
                .where(db.adaptive_runs.c.state == "active")
            )
            <= 3
        )


def test_sweep_reproduces_seed_outcomes_with_no_batch_approval_or_creation(batch_app):
    from decisionops.agents.investigation_worker import work_once
    from decisionops.store import schema as db
    import sqlalchemy as sa

    engine, api, _ = batch_app
    cases = ids_for(engine)
    invalid = api.post(
        START, json={"case_ids": cases, "approve": True, "execute": True}, headers=AUTH
    )
    assert invalid.status_code == 422
    started = api.post(START, json={"case_ids": cases}, headers=AUTH).json()
    path = "/api/investigation-batches/" + started["batch_id"]
    for _ in cases:
        work_once(engine)

    response = api.get(path, headers=AUTH)
    assert response.status_code == 200
    rows = response.json()["rows"]
    assert len({row["run_id"] for row in rows}) == 12
    assert [row["number"] for row in rows] == [f"#FR-{number}" for number in range(10501, 10513)]
    assert [(row["state"], row["reason_code"]) for row in rows] == [
        *([("ready", "proposal_ready")] * 4),
        ("waiting", "still_in_transit"),
        ("waiting", "overdue_in_transit"),
        ("waiting", "already_compensated"),
        ("manager", "carrier_events_conflict"),
        ("manager", "history_incomplete"),
        ("manager", "partial_shipment"),
        ("manager", "carrier_unavailable"),
        ("manager", "delivered_nonreceipt"),
    ]
    assert all(row["draft"] and row["elapsed_seconds"] is not None for row in rows)
    assert api.post(path + "/approve", json={}, headers=AUTH).status_code == 404
    assert api.post(path + "/execute", json={}, headers=AUTH).status_code == 404
    ready = "/api/cases/" + rows[0]["case_id"]
    detail = api.get(ready, headers=AUTH).json()
    assert (
        api.post(
            ready + "/review",
            headers=AUTH,
            json={
                "proposal_id": detail["proposal_id"],
                "generation": detail["generation"],
                "content_hash": detail["proposal"]["content_hash"],
                "decision": "approve",
            },
        ).status_code
        == 403
    )
    assert (
        api.post(ready + "/execute", headers=AUTH, json={"operation_id": "unapproved"}).status_code
        == 403
    )
    with engine.connect() as c:
        for table in (db.reviews, db.operations, db.replacement_orders):
            assert c.scalar(sa.select(sa.func.count()).select_from(table)) == 0


@pytest.mark.parametrize("mode", ["shadow", "on"])
def test_policy_sweep_records_shadow_decisions_or_confirms_only_ready_cases(
    batch_app, mode, monkeypatch
):
    from datetime import timedelta

    import sqlalchemy as sa

    from decisionops.agents import run_jobs
    from decisionops.agents.investigation_worker import work_once
    from decisionops.domain.cases import clock
    from decisionops.store import schema as db
    from decisionops.store.approval_automation import advance

    # This test checks policy outcomes, not lease expiry. Keep ownership
    # stable on a loaded test host; the recovery tests cover short leases.
    claim = run_jobs.claim

    def claim_for_policy_test(*args, **kwargs):
        return claim(*args, **{**kwargs, "lease_seconds": 180})

    monkeypatch.setattr(run_jobs, "claim", claim_for_policy_test)
    store = "demo-store"
    engine, api, other = batch_app
    manager = ("batch-manager", "fictional-manager-only")
    settings = {
        "mode": mode,
        "expected_version": 0,
        "rules": {"actions": ["replace", "refund"], "limit_minor": 3000, "undo_minutes": 1},
        "override_reason": "Isolated fictional acceptance run" if mode == "on" else None,
    }
    assert api.post("/api/approval-policy", json=settings, headers=AUTH).status_code == 403
    response = api.post("/api/approval-policy", json=settings, auth=manager)
    assert response.status_code == 200, response.text
    assert other.get("/api/approval-policy", auth=manager).json()["policy"]["mode"] == "off"

    cases = ids_for(engine)
    body = {"case_ids": cases, "request_id": "policy-sweep"}
    response = api.post(START, json=body, headers=AUTH)
    assert response.status_code == 202, response.text
    for _ in cases:
        work_once(engine)
    with engine.begin() as c:
        now = clock(c)
        decisions = [result for _ in cases if (result := advance(c, store, now))]
        count = sa.select(sa.func.count()).select_from(db.replacement_orders)
        assert c.scalar(count) == 0

    if mode == "shadow":
        assert len(decisions) == 12
        assert sum(row["decision"] == "would_approve" for row in decisions) == 3
        for case_id in cases[:4]:
            path = "/api/cases/" + case_id
            detail = api.get(path, auth=manager).json()
            review = api.post(
                path + "/review",
                auth=manager,
                json={
                    "generation": detail["generation"],
                    "proposal_id": detail["proposal_id"],
                    "content_hash": detail["proposal"]["content_hash"],
                    "decision": "approve",
                    "reason": "Verified loss and clean compensation history",
                },
            )
            assert review.status_code == 200, review.text
        dashboard = api.get("/api/approval-policy", auth=manager).json()["shadow"]
        assert dashboard["statistics"]["agreed"] == 3
        assert dashboard["statistics"]["reviewed"] == 4
        disagreement = next(
            row for row in dashboard["observations"] if row["reason"] == "value_outside_policy"
        )
        assert disagreement["human_reason"] == "Verified loss and clean compensation history"
        assert dashboard["statistics"]["unsafe"] == 0
        assert len(dashboard["observations"]) == 12
        on = {**settings, "mode": "on", "expected_version": 1}
        # Four reviewed cases are fewer than the minimum, so Automatic needs a recorded reason.
        refused = api.post(
            "/api/approval-policy", auth=manager, json={**on, "override_reason": None}
        )
        assert refused.status_code == 409, refused.text
        enabled = api.post(
            "/api/approval-policy",
            auth=manager,
            json={**on, "override_reason": "Isolated fictional acceptance run"},
        )
        assert enabled.status_code == 200, enabled.text
    else:
        assert len(decisions) == 4
        assert sum(row["decision"] == "approve" for row in decisions) == 3
        assert [row["reason"] for row in decisions if row["decision"] == "manual"] == [
            "value_outside_policy"
        ]
        with engine.begin() as c:
            due = now + timedelta(minutes=1)
            confirmations = [advance(c, store, due) for _ in range(3)]
            assert sorted(row["status"] for row in confirmations) == [
                "cancelled",
                "confirmed",
                "confirmed",
            ], confirmations
            # The first canvas tote reservation changes the shared inventory version.
            # The second canvas tote approval must expire rather than reuse stale evidence.
            cancelled = next(
                row["case_id"] for row in confirmations if row["status"] == "cancelled"
            )
            assert cancelled in {cases[0], cases[3]}
            assert (
                c.scalar(
                    sa.select(sa.func.count())
                    .select_from(db.case_events)
                    .where(
                        db.case_events.c.case_id == cancelled,
                        db.case_events.c.kind == "approval_invalidated",
                    )
                )
                == 1
            )
            assert advance(c, store, due) is None
            assert c.scalar(count) == 2
            assert c.scalar(sa.select(sa.func.count()).select_from(db.reservations)) == 2
            assert c.scalars(sa.select(db.reviews.c.actor).distinct()).all() == ["policy:1"]
            assert (
                c.scalar(
                    sa.select(sa.func.count())
                    .select_from(db.cases)
                    .where(db.cases.c.status != "executed")
                )
                == 10
            )


def test_disjoint_batches_share_one_store_admission_limit(batch_app):
    engine, api, _ = batch_app
    cases = ids_for(engine)
    with ThreadPoolExecutor(2) as executor:
        futures = [
            executor.submit(api.post, START, json={"case_ids": group}, headers=AUTH)
            for group in (cases[:6], cases[6:])
        ]
        replies = [future.result(timeout=15) for future in futures]
    assert [reply.status_code for reply in replies] == [202, 202]
    results = [reply.json() for reply in replies]
    assert len({batch["batch_id"] for batch in results}) == 2
    entries = [entry for batch in results for entry in batch["entries"]]
    assert sum("run_id" in entry for entry in entries) == 3
    assert sum(entry.get("pending", False) for entry in entries) == 9


def test_batch_admission_sees_a_manual_job_committed_while_waiting_for_case_lock(batch_app):
    from sqlalchemy import event

    from decisionops.domain.jobs import enqueue

    engine, api, _ = batch_app
    case = ids_for(engine)[0]
    attempted = Event()

    def observe(connection, cursor, statement, parameters, context, many):
        if "FOR UPDATE OF commerce_cases" in statement:
            attempted.set()

    event.listen(engine, "before_cursor_execute", observe)
    try:
        with ThreadPoolExecutor(1) as executor:
            with (
                engine.connect().execution_options(isolation_level="READ COMMITTED") as c,
                c.begin(),
            ):
                enqueue(c, case, "investigate")
                pending = executor.submit(api.post, START, json={"case_ids": [case]}, headers=AUTH)
                assert attempted.wait(3)
            response = pending.result(timeout=10)
    finally:
        event.remove(engine, "before_cursor_execute", observe)

    assert response.status_code == 202
    assert response.json()["entries"] == [{"case_id": case, "skip": "A check is already queued"}]
