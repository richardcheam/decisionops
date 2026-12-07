"""The reset is explicit, approver-only and limited to the fictional store."""

from test_commerce_sweep_seed import sweep as sweep


def test_demo_reset_recreates_one_fresh_sweep(sweep, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    import sqlalchemy as sa

    from decisionops.api.app import create_app
    from decisionops.store import schema as db

    engine, _ = sweep
    monkeypatch.setenv("COMMERCE_ENABLE_DEMO_RESET", "1")
    manager = ("operator", "fictional-manager-reset")
    staff = ("helper", "fictional-helper-reset")
    app = create_app(
        engine,
        password=manager[1],
        staff_accounts={staff[0]: {"password": staff[1], "role": "staff"}},
        customer_accounts={
            "camille": {"password": "fictional-camille-checks", "customer_id": "camille"},
        },
    )
    from decisionops.llm.public_budget import PublicModelBudget

    with engine.connect() as connection:
        schema = connection.exec_driver_sql("SELECT current_schema()").scalar_one()
    budget = PublicModelBudget(engine, control_schema=schema)
    reservation = budget.reserve(100)
    budget.settle(reservation, 80)
    with TestClient(app) as client:
        status = client.get("/api/demo-data", auth=manager)
        assert status.status_code == 200 and status.json()["aging"]
        assert client.post("/api/demo-data/reset", auth=staff, json={}).status_code == 403
        assert client.post("/api/demo-data/reset", json={}).status_code == 401
        for _ in range(2):
            response = client.post("/api/demo-data/reset", auth=manager, json={})
            assert response.status_code == 200, response.text
            assert not response.json()["aging"]
            assert budget.snapshot()["daily_used_nanos"] == 80
            assert response.json()["clock"] == response.json()["seeded_at"]
            with engine.connect() as connection:
                assert connection.scalar(sa.select(sa.func.count()).select_from(db.orders)) == 22
                assert connection.scalar(sa.select(sa.func.count()).select_from(db.customers)) == 8
                assert (
                    connection.scalar(sa.select(sa.func.count()).select_from(db.customer_reports))
                    == 12
                )

        customer = ("camille", "fictional-camille-checks")
        orders = client.get("/customer-api/orders", auth=customer).json()
        assert {order["display_number"] for order in orders} >= {"#FR-10501", "#FR-10509"}
        conversation = client.post("/customer-api/conversations", auth=customer, json={}).json()
        messages = "/customer-api/conversations/" + conversation["id"] + "/messages"
        response = client.post(
            messages,
            auth=customer,
            json={
                "message": "What did I order in #FR-10501?",
                "request_id": "owned-display",
            },
        )
        assert response.status_code == 200 and "#FR-10501" in response.json()["text"]
        assert "LOST-1" not in response.json()["text"]
        response = client.post(
            messages,
            auth=customer,
            json={
                "message": "What did I order in #FR-10502?",
                "request_id": "other-display",
            },
        )
        assert response.status_code == 404
