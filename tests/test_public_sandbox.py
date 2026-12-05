"""Public visitors share admission but never share fictional business records."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
from threading import Barrier, Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from decisionops.api.app import create_app
from decisionops.store.database import database_engine


@pytest.fixture
def sandbox(monkeypatch):
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("PostgreSQL integration is opt-in")
    monkeypatch.setenv("COMMERCE_PUBLIC_DEMO", "1")
    monkeypatch.setenv("COMMERCE_PUBLIC_BEDROCK", "0")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.setenv("COMMERCE_SANDBOX_DATABASE_URL", url)
    monkeypatch.setenv("COMMERCE_SANDBOX_MAX_ACTIVE", "2")
    monkeypatch.setenv("COMMERCE_SANDBOX_REQUESTS_PER_MINUTE", "12")
    monkeypatch.setenv("COMMERCE_ENABLE_DEMO_RESET", "1")
    engine = database_engine(url)
    app = create_app(origins={"https://testserver"})
    with visitor_client(app) as client:
        yield client, engine
    engine.dispose()


def visitor_client(app):
    unique = uuid4().hex
    address = f"2001:db8:{unique[:4]}:{unique[4:8]}::1"
    return TestClient(app, base_url="https://testserver", client=(address, 50429))


def start(client):
    return client.post("/demo-api/session", json={}, headers={"Origin": "https://testserver"})


def end(client):
    return client.request(
        "DELETE", "/demo-api/session", json={}, headers={"Origin": "https://testserver"}
    )


def test_visitor_cookie_binds_both_views_and_isolates_writes(sandbox):
    one, engine = sandbox
    assert one.get("/api/session", auth=("operator", "local-password-long")).status_code == 401
    assert one.get("/customer-api/session").status_code == 401
    response = start(one)
    assert response.status_code == 201
    assert datetime.fromisoformat(response.json()["expires_at"]) > datetime.now(timezone.utc)
    assert all(
        flag in response.headers["set-cookie"] for flag in ("Secure", "HttpOnly", "SameSite=strict")
    )
    try:
        assert one.get("/api/session").json()["role"] == "approver"
        assert one.get("/customer-api/session").json()["customer_id"] == "camille"
        assert any(order["id"] == "LOST-1" for order in one.get("/customer-api/orders").json())
        reply_case = next(
            case for case in one.get("/api/cases").json() if case["order_id"] == "LOST-1"
        )
        case_url = "/api/cases/" + reply_case["id"]
        message = "We’re checking what happened with your parcel."
        assert one.post(
            case_url + "/customer-replies", json={"message": message, "request_id": "visitor-reply"}
        ).is_success
        updates = one.get("/customer-api/notifications").json()["items"]
        assert any(update["body"] == message for update in updates)
        assert one.get("/api/demo-data").status_code == 404
        assert one.post("/api/demo-data/reset", json={}).status_code == 404
        staff_chat = one.post("/api/conversations", json={}).json()["id"]
        customer_chat = one.post("/customer-api/conversations", json={}).json()["id"]
        with visitor_client(one.app) as two:
            assert start(two).status_code == 201
            try:
                assert two.get(case_url).status_code == 404
                assert two.get(f"/customer-api/conversations/{customer_chat}").status_code == 404
                assert (
                    two.post(
                        f"/api/conversations/{staff_chat}/select", json={"case_id": None}
                    ).status_code
                    == 404
                )
                updates = two.get("/customer-api/notifications").json()["items"]
                assert all(update["body"] != message for update in updates)
            finally:
                assert end(two).status_code == 204
        with engine.connect() as connection:
            assert connection.exec_driver_sql("SELECT current_schema()").scalar_one() == "public"
    finally:
        assert end(one).status_code == 204
    assert one.get("/api/session").status_code == 401


def test_concurrent_visitors_are_capped_and_a_slot_can_be_reused(sandbox):
    lead, _ = sandbox
    barrier = Barrier(3)

    def visitor(_):
        client = visitor_client(lead.app)
        barrier.wait(timeout=10)
        return client, start(client)

    with ThreadPoolExecutor(max_workers=3) as pool:
        arrivals = list(pool.map(visitor, range(3)))
    try:
        assert sorted(response.status_code for _, response in arrivals) == [201, 201, 429]
        admitted, _ = next(pair for pair in arrivals if pair[1].status_code == 201)
        rejected, response = next(pair for pair in arrivals if pair[1].status_code == 429)
        assert "full" in response.json()["detail"]
        assert end(admitted).status_code == 204
        assert start(rejected).status_code == 201
    finally:
        for client, _ in arrivals:
            end(client)
            client.close()


def test_origin_expiry_cleanup_and_request_rate(sandbox):
    client, engine = sandbox
    assert (
        client.post(
            "/demo-api/session", json={}, headers={"Origin": "https://elsewhere.test"}
        ).status_code
        == 403
    )
    assert start(client).status_code == 201
    try:
        statuses = [client.get("/api/session").status_code for _ in range(25)]
        assert statuses[:12] == [200] * 12
        assert 429 in statuses[12:]
        with engine.begin() as connection:
            schema = connection.exec_driver_sql(
                "UPDATE public.commerce_demo_sessions SET expires_at=now() RETURNING schema_name"
            ).scalar_one()
        assert client.get("/api/session").status_code == 401
        from decisionops.store.sandbox import SandboxRegistry

        registry = SandboxRegistry(engine)
        registry.cleanup()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql("SELECT to_regnamespace(%s)", (schema,)).scalar_one()
                is None
            )
    finally:
        end(client)


def test_worker_processes_and_removes_only_the_visitor_checkpoint_schemas(sandbox):
    from decisionops.agents import checkpoints, graph
    from decisionops.agents.sandbox_worker import run_cycle
    from decisionops.store.sandbox import SandboxRegistry

    client, engine = sandbox
    assert start(client).status_code == 201
    registry = SandboxRegistry(engine)
    (schema,) = registry.active_schemas()
    names = (schema, graph.graph_schema(schema), checkpoints.adaptive_schema(schema))
    try:
        case = next(
            case for case in client.get("/api/cases").json() if case["order_id"] == "LOST-1"
        )
        result = client.post(f"/api/cases/{case['id']}/investigate", json={})
        assert result.status_code == 202
        run_cycle(registry, set(), Event())
        job = client.get("/api/jobs/" + result.json()["id"]).json()
        assert job["status"] == "completed", job
        with engine.connect() as connection:
            for name in names:
                assert (
                    connection.exec_driver_sql(
                        "SELECT to_regnamespace(%s)::text", (name,)
                    ).scalar_one()
                    == name
                )
    finally:
        assert end(client).status_code == 204
    registry.cleanup()
    with engine.connect() as connection:
        for name in names:
            assert (
                connection.exec_driver_sql("SELECT to_regnamespace(%s)", (name,)).scalar_one()
                is None
            )
