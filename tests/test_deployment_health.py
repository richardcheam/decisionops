from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from decisionops.api.app import create_app


class OfflineDatabase:
    def connect(self):
        raise OperationalError("connect", None, RuntimeError("offline"))


def test_production_liveness_is_independent_from_database_readiness(monkeypatch):
    monkeypatch.setenv("COMMERCE_SPLIT_HEALTH_PROBES", "1")
    app = create_app(engine=OfflineDatabase(), password="test-password-16-chars")
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "live"}
        assert client.get("/ready").status_code == 503


def test_local_health_keeps_database_readiness_contract(monkeypatch):
    monkeypatch.delenv("COMMERCE_SPLIT_HEALTH_PROBES", raising=False)
    app = create_app(engine=OfflineDatabase(), password="test-password-16-chars")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 503
        assert client.get("/ready").status_code == 503
