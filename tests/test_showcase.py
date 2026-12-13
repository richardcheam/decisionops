"""The owner's showcase store: keys exist only there, never in a visitor sandbox (M17 production)."""

from pathlib import Path
from urllib.parse import quote
import os
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
import yaml

from decisionops.store import agent_keys, showcase
from decisionops.store.database import database_engine

ROOT = Path(__file__).resolve().parents[1]
BASE = os.environ.get("COMMERCE_TEST_DATABASE_URL")


def scoped(schema):
    return BASE + "?options=" + quote(f"-csearch_path={schema}", safe="")


def test_every_command_refuses_a_database_that_is_not_the_showcase(monkeypatch):
    monkeypatch.delenv("COMMERCE_PUBLIC_DEMO", raising=False)
    monkeypatch.delenv("COMMERCE_SANDBOX_DATABASE_URL", raising=False)
    plain = "postgresql+psycopg://u:p@db:5432/decisionops"
    for url in (
        plain,
        plain + "?options=-csearch_path%3Dpublic",
        plain + "?options=-csearch_path%3Dvisitor_abc%2Cpublic",
        plain + "?options=-csearch_path%3Dpublic%2Cshowcase",
        # A fallback schema could hide a missing showcase schema behind an already migrated one.
        plain + "?options=-csearch_path%3Dshowcase%2Cpublic",
    ):
        with pytest.raises(showcase.NotAShowcase):
            showcase.showcase_schema(url)
    good = plain + "?options=-csearch_path%3Dshowcase"
    assert showcase.showcase_schema(good) == "showcase"
    monkeypatch.setenv("COMMERCE_PUBLIC_DEMO", "1")
    with pytest.raises(showcase.NotAShowcase):
        showcase.showcase_schema(good)
    monkeypatch.delenv("COMMERCE_PUBLIC_DEMO")
    monkeypatch.setenv("COMMERCE_SANDBOX_DATABASE_URL", plain)
    with pytest.raises(showcase.NotAShowcase):
        showcase.showcase_schema(good)


@pytest.fixture
def store(monkeypatch):
    if not BASE:
        pytest.skip("PostgreSQL integration is opt-in")
    monkeypatch.delenv("COMMERCE_PUBLIC_DEMO", raising=False)
    monkeypatch.delenv("COMMERCE_SANDBOX_DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "COMMERCE_INTEGRATION_SECRET", "fictional-showcase-integration-secret-32chars"
    )
    schema = "showcase_test_" + uuid4().hex[:12]
    url = scoped(schema)
    monkeypatch.setenv("COMMERCE_DATABASE_URL", url)
    admin = database_engine(BASE)
    assert showcase.prepare() == schema
    engine = database_engine(url)
    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as c:
        config.attributes["connection"] = c
        command.upgrade(config, "head")
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as c:
            c.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.dispose()


def test_the_owner_issues_scopes_and_revokes_keys_on_the_server(store):
    assert showcase.seed_if_empty() == {"seeded": True}
    assert showcase.seed_if_empty() == {"seeded": False}
    read = showcase.run(["issue-agent-key", "--label", "read only"])
    full = showcase.run(
        ["issue-agent-key", "--label", "Claude Desktop", "--investigate", "--daily", "3"]
    )
    assert read["secret"].startswith("dok_") and read["can_investigate"] is False
    assert full["can_investigate"] is True
    with store.connect() as c:
        row = agent_keys.authenticate(c, full["secret"])
        assert row["daily_investigations"] == 3 and row["created_by"] == "owner:cli"
        assert row["store_id"] == "demo-store"
    intake = showcase.run(["issue-intake-key", "--label", "helpdesk"])
    assert intake["id"].startswith("ik_") and intake["signing_secret"]
    listed = showcase.run(["keys"])
    assert {k["label"] for k in listed["agent_keys"]} == {"read only", "Claude Desktop"}
    assert [k["label"] for k in listed["intake_keys"]] == ["helpdesk"]
    # Settings: a webhook URL, and auto-investigation off until the owner switches it on.
    assert showcase.run(["settings"])["auto_investigate"] is False
    changed = showcase.run(
        ["settings", "--webhook-url", "https://hooks.example.com/x", "--auto-investigate", "on"]
    )
    assert changed["auto_investigate"] is True and changed["webhook_secret"]
    with pytest.raises(ValueError):
        showcase.run(["settings", "--webhook-url", "http://hooks.example.com/x"])
    # Revocation takes effect at once, for both kinds.
    showcase.run(["revoke", full["id"]])
    showcase.run(["revoke", intake["id"]])
    with store.connect() as c:
        assert agent_keys.authenticate(c, full["secret"]) is None
        assert agent_keys.authenticate(c, read["secret"]) is not None


def test_a_public_visitor_sandbox_has_no_key_or_integration_routes(monkeypatch):
    if not BASE:
        pytest.skip("PostgreSQL integration is opt-in")
    from fastapi.testclient import TestClient

    from decisionops.api.app import create_app

    monkeypatch.setenv("COMMERCE_PUBLIC_DEMO", "1")
    monkeypatch.setenv("COMMERCE_PUBLIC_BEDROCK", "0")
    monkeypatch.setenv("COMMERCE_SANDBOX_DATABASE_URL", BASE)
    app = create_app(origins={"https://testserver"})
    unique = uuid4().hex
    address = f"2001:db8:{unique[:4]}:{unique[4:8]}::1"
    with TestClient(app, base_url="https://testserver", client=(address, 50429)) as client:
        started = client.post(
            "/demo-api/session", json={}, headers={"Origin": "https://testserver"}
        )
        assert started.status_code == 201
        try:
            assert client.get("/api/session").status_code == 200  # a real visitor session
            for path in (
                "/api/agent-keys",
                "/api/integrations/settings",
                "/api/approval-links/x",
                "/api/approval-links/page.js",
            ):
                # Not found at all (the routes are absent), not merely "needs a login".
                assert client.get(path).status_code in (404, 405), path
            assert client.post("/api/v1/intake/messages", json={}).status_code in (401, 404, 405)
        finally:  # free the sandbox slot for other tests
            client.request(
                "DELETE", "/demo-api/session", json={}, headers={"Origin": "https://testserver"}
            )


# --- the production files --------------------------------------------------------------

SHOWCASE_SERVICES = (
    "showcase-api",
    "agent-mcp",
    "webhook-worker",
    "showcase-investigator",
    "showcase-worker",
)


def production():
    return yaml.safe_load((ROOT / "deploy/production/compose.prod.yaml").read_text())["services"]


def test_the_showcase_services_are_a_separate_private_mode_store():
    services = production()
    for name in (*SHOWCASE_SERVICES, "showcase-setup"):
        service = services[name]
        environment = service["environment"]
        assert environment["COMMERCE_PUBLIC_DEMO"] == "0", name
        assert "COMMERCE_SANDBOX_DATABASE_URL" not in environment, name
        url = environment["COMMERCE_DATABASE_URL"]
        assert url.endswith("-csearch_path%3Dshowcase"), name  # one schema, no fallback
        assert "ports" not in service, name  # only the proxy is published
        assert service["read_only"] is True and service["cap_drop"] == ["ALL"], name
    assert all(services[name]["profiles"] == ["showcase"] for name in SHOWCASE_SERVICES)
    assert services["showcase-setup"]["profiles"] == ["showcase-maintenance"]
    # The visitor services never see the showcase secrets or schema.
    for name in ("api", "staff-investigator"):
        environment = services[name]["environment"]
        assert "COMMERCE_APPROVAL_LINK_SECRET" not in environment
        assert "COMMERCE_INTEGRATION_SECRET" not in environment
        assert "showcase" not in environment["COMMERCE_DATABASE_URL"]
    # The liveness probe must stay cheap, or it starves the database every few seconds.
    assert services["showcase-api"]["environment"]["COMMERCE_SPLIT_HEALTH_PROBES"] == "1"
    commands = " ".join(" ".join(services["agent-mcp"]["command"]).split())
    assert "decisionops.mcp.agent:create_app" in commands
    assert "decisionops.agents.webhook_worker" in " ".join(services["webhook-worker"]["command"])


def test_the_proxy_routes_only_the_showcase_surface_and_not_key_issuing():
    caddy = (ROOT / "deploy/production/Caddyfile").read_text()
    assert "@showcase path /api/v1/* /api/approval-links/*" in caddy
    assert "reverse_proxy showcase-api:8000" in caddy
    assert "@mcp path /mcp /mcp/*" in caddy and "reverse_proxy agent-mcp:8766" in caddy
    # The showcase routes come before the generic /api/* route, which belongs to the visitor API.
    assert caddy.index("@showcase") < caddy.index("@backend")
    assert "agent-keys" not in caddy and "integrations" not in caddy
    assert "unsafe-inline" not in caddy


def test_the_release_script_accepts_the_showcase_secrets_only_together():
    script = (ROOT / "deploy/production/release.sh").read_text()
    for name in (
        "COMMERCE_SHOWCASE",
        "COMMERCE_SHOWCASE_PASSWORD",
        "COMMERCE_APPROVAL_LINK_SECRET",
        "COMMERCE_INTEGRATION_SECRET",
    ):
        assert f'"{name}"' in script or name in script
    assert "COMPOSE_PROFILES=showcase" in script
    assert "run --rm --no-deps showcase-setup" in script
    # Private mode (no --public) never accepts them: the awk rejects every other key there.
    assert "!public_host { exit 1 }" in script
    assert script.index("!public_host { exit 1 }") < script.index('"COMMERCE_SHOWCASE"')
