import os
from types import SimpleNamespace

import pytest


def test_seeded_judgement_roster_shows_four_paths_and_leaves_cases_read_only(monkeypatch):
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires disposable PostgreSQL")

    from fastapi.testclient import TestClient

    from decisionops.api.app import create_app
    from decisionops.store.judgement_seed import seed_judgement_cases
    from decisionops.store.portfolio_seed import seed
    from evals.database import isolated_schema

    records = []

    def emit(trace_id, event, **fields):
        records.append((trace_id, event, fields))

    monkeypatch.setattr(
        "decisionops.agents.observability.configured_tracer",
        lambda: SimpleNamespace(enabled=False, emit=emit),
    )
    for setting in (
        "COMMERCE_ENABLE_DEMO_RESET",
        "COMMERCE_JUDGEMENT_ENABLED",
        "COMMERCE_JUDGEMENT_DEMO",
    ):
        monkeypatch.setenv(setting, "1")
    password = "fictional-test-password"
    with isolated_schema(url) as engine:
        seed(engine)
        with engine.begin() as c:
            cases = seed_judgement_cases(c)
            assert seed_judgement_cases(c) == cases

        def state():
            with engine.connect() as c:
                return c.exec_driver_sql(
                    "SELECT (SELECT count(*) FROM commerce_proposals), "
                    "(SELECT count(*) FROM commerce_reviews), "
                    "(SELECT count(*) FROM commerce_operations)"
                ).one()

        initial = state()
        paths = []
        app = create_app(engine, username="staff", password=password)
        with TestClient(app) as client:
            for case_id in cases:
                response = client.get(
                    f"/api/cases/{case_id}/resolution-options", auth=("staff", password)
                )
                assert response.status_code == 200, response.text
                roster = response.json()
                path = roster["decision_path"]
                assert path["simulated"] is True
                assert path["provider_cost_usd"] == 0
                assert path["action"] is None or path["action"] in {
                    o["action"] for o in roster["options"]
                }
                paths.append(path["path"])
        assert state() == initial
    assert paths == ["rules", "small", "large", "human"]
    assert [fields["output"]["path"] for _, kind, fields in records if kind == "stop"] == paths
