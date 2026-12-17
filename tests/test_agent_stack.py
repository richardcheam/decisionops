"""The demo stack carries the agent services (M17-D), wired so they work and stay local."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def compose():
    return yaml.safe_load((ROOT / "compose.yaml").read_text())


def test_agent_mcp_is_published_on_loopback_and_reachable():
    service = compose()["services"]["agent-mcp"]
    # The default network is internal, which cannot publish a port: ingress is required.
    assert "ingress" in service["networks"] and "default" in service["networks"]
    assert all(port.startswith("127.0.0.1:") for port in service["ports"])
    command = " ".join(service["command"])
    assert "decisionops.mcp.agent:create_app" in command and "--factory" in command
    assert service["cap_drop"] == ["ALL"] and service["read_only"] is True


def test_webhook_worker_and_secrets_are_wired_without_committing_any():
    services = compose()["services"]
    assert "decisionops.agents.webhook_worker" in " ".join(services["webhook-worker"]["command"])
    for name in ("api", "agent-mcp", "webhook-worker"):
        environment = services[name]["environment"]
        assert "COMMERCE_APPROVAL_LINK_SECRET" in environment
        assert "COMMERCE_INTEGRATION_SECRET" in environment
        for key in ("COMMERCE_APPROVAL_LINK_SECRET", "COMMERCE_INTEGRATION_SECRET"):
            # A variable reference, never a literal secret.
            assert environment[key].startswith("${"), (name, key)
    assert ".demo-secrets" in (ROOT / ".gitignore").read_text().split()


def test_the_image_installs_the_mcp_group_and_the_check_imports_it():
    dockerfile = (ROOT / "deploy/local/Dockerfile.app").read_text()
    assert "--only-group commerce-mcp" in dockerfile
    check = (ROOT / "scripts/verify_image_runtime.py").read_text()
    assert "decisionops.mcp.agent" in check and "webhook_worker" in check


def test_the_webhook_receiver_exception_is_not_set_in_any_stack_file():
    # The loopback receiver allowance is for the scripted story only.
    for name in ("compose.yaml", "compose.prod.yaml", "scripts/demo.sh"):
        path = ROOT / name
        if path.exists():
            assert "COMMERCE_WEBHOOK_LOCAL_RECEIVER" not in path.read_text(), name


def test_the_agent_server_picks_the_same_investigation_mode_as_the_app(monkeypatch):
    from decisionops.llm import public_bedrock
    from decisionops.mcp import agent

    class Stub:
        model = "eu.amazon.nova-micro-v1:0"

    monkeypatch.setattr(public_bedrock, "PublicBedrockModel", Stub)
    monkeypatch.delenv("COMMERCE_PUBLIC_DEMO", raising=False)
    monkeypatch.setenv("COMMERCE_STAFF_INVESTIGATION_MODE", "bedrock")
    # "bedrock" is not a worker mode: it means llm with the Bedrock model, as in the main app.
    assert agent.resolve_mode() == ("llm", "eu.amazon.nova-micro-v1:0")
    monkeypatch.setenv("COMMERCE_STAFF_INVESTIGATION_MODE", "mock-specialists")
    assert agent.resolve_mode() == ("mock-specialists", None)
    monkeypatch.delenv("COMMERCE_STAFF_INVESTIGATION_MODE")
    assert agent.resolve_mode() == ("rules", None)


def test_the_public_deployment_refuses_the_local_receiver_exception(monkeypatch):
    import pytest
    from sqlalchemy import create_engine

    from decisionops.mcp import agent
    from decisionops.net import safe_http

    monkeypatch.setenv("COMMERCE_WEBHOOK_LOCAL_RECEIVER", "127.0.0.1:9911")
    monkeypatch.delenv("COMMERCE_PUBLIC_DEMO", raising=False)
    safe_http.refuse_local_receiver_in_public()  # a local demo may set it
    monkeypatch.setenv("COMMERCE_PUBLIC_DEMO", "1")
    with pytest.raises(RuntimeError, match="local demos only"):
        safe_http.refuse_local_receiver_in_public()
    with pytest.raises(RuntimeError, match="local demos only"):
        agent.create_app(create_engine("sqlite://"), mode="rules")
    from decisionops.api.app import create_app

    with pytest.raises(RuntimeError, match="local demos only"):
        create_app(create_engine("sqlite://"))
    monkeypatch.setenv("COMMERCE_WEBHOOK_LOCAL_RECEIVER", " ")
    safe_http.refuse_local_receiver_in_public()


def test_the_mcp_server_accepts_the_public_host_and_nothing_else(monkeypatch):
    from decisionops.mcp import agent

    monkeypatch.delenv("COMMERCE_WEB_URL", raising=False)
    local = agent.transport_security()
    assert local.enable_dns_rebinding_protection is True
    assert "evil.example.com" not in local.allowed_hosts
    monkeypatch.setenv("COMMERCE_WEB_URL", "https://203-0-113-9.sslip.io")
    public = agent.transport_security()
    assert "203-0-113-9.sslip.io" in public.allowed_hosts
    assert "https://203-0-113-9.sslip.io" in public.allowed_origins
    assert public.enable_dns_rebinding_protection is True
    assert not [h for h in public.allowed_hosts if h in ("*", "*:*")]


def test_the_approval_page_has_no_inline_script_or_style():
    from decisionops.api import agent_access

    html = agent_access.page("Approve", "<p>x</p>", token="abc" * 5).body.decode()
    assert "<script>" not in html and "<style>" not in html and "style=" not in html
    assert '<script src="/api/approval-links/page.js">' in html
    assert 'href="/api/approval-links/page.css"' in html
    script = agent_access.APPROVE_JS
    assert "'/api/approval-links/approve'" in script and "'/api/approval-links/confirm'" in script
    assert "fetch(path" in script and "innerHTML" not in script  # text only, never markup
