"""Staff delivery replies and customer-scoped notifications on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from uuid import uuid4

import pytest


STAFF = ("helper", "fictional-support-password")
CAMILLE = ("camille", "fictional-camille-password")
ALEX = ("alex", "fictional-alex-password")
MANAGER = ("operator", "fictional-manager-password")


@pytest.fixture
def updates():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy.engine import make_url
    from decisionops.api.app import create_app
    from decisionops.store.database import database_engine
    from decisionops.store.portfolio_seed import seed

    schema = "customer_updates_" + uuid4().hex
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
        seed(engine)
        settings = {
            "username": MANAGER[0],
            "password": MANAGER[1],
            "staff_investigation_mode": "rules",
            "staff_accounts": {STAFF[0]: {"password": STAFF[1], "role": "staff"}},
            "customer_accounts": {
                user: {"password": password, "customer_id": user}
                for user, password in (CAMILLE, ALEX)
            },
        }
        with TestClient(create_app(engine, **settings), raise_server_exceptions=False) as client:
            case = next(
                row["case_id"]
                for row in client.get("/api/exceptions", auth=STAFF).json()
                if row["order_id"] == "LOST-1"
            )
            yield client, engine, case, settings
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
        admin.dispose()


def test_staff_reply_replays_once_and_follows_owned_case_across_threads(updates):
    client, _, case_id, _ = updates
    path = f"/api/cases/{case_id}/customer-messages"
    payload = {"message": "We’re checking your parcel.", "request_id": "reply-check"}
    first = client.post(path, auth=STAFF, json=payload)
    assert first.status_code == 200, first.text
    replay = client.post(path, auth=STAFF, json=payload)
    assert replay.json() == first.json()
    changed = client.post(path, auth=STAFF, json={**payload, "message": "A different reply."})
    assert changed.status_code == 409

    thread = client.post("/customer-api/conversations", auth=CAMILLE, json={}).json()["id"]
    view = client.get("/customer-api/conversations/" + thread, auth=CAMILLE).json()
    assert [row["response"] for row in view["messages"]] == [
        {"intent": "staff_reply", "text": payload["message"], "case_id": case_id}
    ]
    feed = client.get("/customer-api/notifications", auth=CAMILLE).json()
    notes = [item for item in feed["items"] if item["kind"] == "message"]
    assert len(notes) == 1
    assert notes[0]["body"] == payload["message"]
    assert notes[0]["display_number"] == "#FR-10501"
    assert notes[0]["read_at"] is None


def test_concurrent_replays_commit_one_reply_and_notice(updates):
    client, engine, case_id, _ = updates
    from sqlalchemy import func, select
    from decisionops.store import schema as db

    path = f"/api/cases/{case_id}/customer-messages"
    payload = {"message": "We received your request.", "request_id": "retry"}
    with ThreadPoolExecutor(max_workers=4) as executor:
        responses = list(
            executor.map(lambda _: client.post(path, auth=STAFF, json=payload), range(4))
        )
    assert [response.status_code for response in responses] == [200] * 4
    assert len({response.json()["sent_at"] for response in responses}) == 1
    assert client.post(path, auth=MANAGER, json=payload).status_code == 409
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(db.case_messages)) == 1
        assert (
            connection.scalar(
                select(func.count())
                .select_from(db.customer_notifications)
                .where(db.customer_notifications.c.kind == "message")
            )
            == 1
        )


def test_staff_send_requires_authentication_and_owned_case(updates):
    client, engine, case_id, settings = updates
    from fastapi.testclient import TestClient
    from decisionops.api.app import create_app
    from decisionops.chat.actions import ModelActionAdapter

    path = f"/api/cases/{case_id}/customer-messages"
    payload = {"message": "We’re checking your parcel.", "request_id": "unauthorized"}
    assert client.post(path, json=payload).status_code == 401
    assert client.post(path, auth=CAMILLE, json=payload).status_code == 401
    assert (
        client.post(
            path, auth=STAFF, json=payload, headers={"Origin": "http://untrusted.invalid"}
        ).status_code
        == 403
    )
    with TestClient(create_app(engine, store_id="other-store", **settings)) as other:
        assert other.post(path, auth=STAFF, json=payload).status_code == 404

    # Selecting an unsupported action in a model response cannot call the send route.
    adapter = ModelActionAdapter(lambda _: {"kind": "send_customer_reply"})
    with TestClient(create_app(engine, action_adapter=adapter, **settings)) as modeled:
        thread = modeled.post("/api/conversations", auth=STAFF, json={}).json()["id"]
        response = modeled.post(
            f"/api/conversations/{thread}/messages",
            auth=STAFF,
            json={"message": "Send an update to the customer.", "request_id": "model-attempt"},
        )
        assert response.status_code == 200
    feed = client.get("/customer-api/notifications", auth=CAMILLE).json()
    assert all(item["kind"] != "message" for item in feed["items"])


def test_customer_reads_only_own_notifications_and_keeps_stable_read_receipts(updates):
    client, _, case_id, _ = updates
    path = "/customer-api/notifications"
    assert client.get(path).status_code == 401
    assert client.get(path, auth=STAFF).status_code == 401
    sent = client.post(
        f"/api/cases/{case_id}/customer-replies",
        auth=STAFF,
        json={"message": "We’re checking your parcel.", "request_id": "mark-read"},
    )
    assert sent.status_code == 200
    old_feed = client.get(path, auth=CAMILLE).json()
    note_id = next(item["id"] for item in old_feed["items"] if item["kind"] == "message")
    other_feed = client.get(path, auth=ALEX).json()
    assert not any(item["id"] == note_id for item in other_feed["items"])
    assert client.post(path + "/read", auth=ALEX, json={"ids": [note_id]}).json() == other_feed
    assert client.get(path, auth=CAMILLE).json() == old_feed
    assert (
        client.post(
            path + "/read",
            auth=CAMILLE,
            json={
                "ids": [note_id],
                "all": True,
            },
        ).status_code
        == 422
    )
    marked = client.post(path + "/read", auth=CAMILLE, json={"ids": [note_id]}).json()
    assert marked["unread"] == old_feed["unread"] - 1
    assert next(item["read_at"] for item in marked["items"] if item["id"] == note_id)
    assert client.post(path + "/read", auth=CAMILLE, json={"ids": [note_id]}).json() == marked
    assert client.post(path + "/read", auth=CAMILLE, json={"all": True}).json()["unread"] == 0
    assert client.get(path, auth=ALEX).json() == other_feed


def test_status_update_and_staff_reply_projection_do_not_expose_internal_text(updates):
    client, _, case_id, _ = updates
    reply_path = f"/api/cases/{case_id}/customer-messages"
    for token in (
        "LOST-1",
        "PARCEL-LOST-1",
        "canvas-tote",
        "carrier_loss",
        "demo-fr-policy-v1",
        case_id,
        "Staff note:",
    ):
        response = client.post(
            reply_path,
            auth=STAFF,
            json={"message": f"{token} about your parcel", "request_id": "private"},
        )
        assert response.status_code == 409, token
    internal_reason = "Internal tracking note for staff only."
    escalated = client.post(
        f"/api/cases/{case_id}/escalate", auth=STAFF, json={"reason": internal_reason}
    )
    assert escalated.status_code == 200
    feed = client.get("/customer-api/notifications", auth=CAMILLE).json()
    assert internal_reason not in str(feed)
    assert STAFF[0] not in str(feed)
    assert any(item["title"] == "Your parcel needs a closer look" for item in feed["items"])


def test_notification_failure_rolls_back_reply_and_case_event(updates, monkeypatch):
    from sqlalchemy import func, select
    from decisionops.store import customer_notifications
    from decisionops.store import schema as db

    client, engine, case_id, _ = updates
    path = f"/api/cases/{case_id}/customer-messages"
    payload = {"message": "We’re checking your parcel.", "request_id": "rollback"}

    def failed_notice(*_):
        raise RuntimeError("Simulated notification failure")

    with monkeypatch.context() as patch:
        patch.setattr(customer_notifications, "record_case_event", failed_notice)
        assert client.post(path, auth=STAFF, json=payload).status_code == 500
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(db.case_messages)) == 0
        assert (
            connection.scalar(
                select(func.count())
                .select_from(db.case_events)
                .where(db.case_events.c.kind == "staff_replied_to_customer")
            )
            == 0
        )
    assert client.post(path, auth=STAFF, json=payload).status_code == 200
