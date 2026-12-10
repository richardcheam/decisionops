"""Shop and carrier ports over MCP: reads, and writes gated by verified tokens."""

import ast
from pathlib import Path

import httpx
import pytest

from test_copilot import MANAGER, chat, copilot_app, drain  # noqa: F401

SECRET = "fictional-platform-write-secret-for-tests-only"
TOKEN = "fictional-platform-token-with-sufficient-length"
STORE = "demo-store"


@pytest.fixture
def platforms(copilot_app, monkeypatch):  # noqa: F811
    from decisionops.mcp.platforms import create_carrier_app, create_shop_app
    from decisionops.platforms.client import CarrierClient, ShopClient

    monkeypatch.setenv("COMMERCE_PLATFORM_WRITE_SECRET", SECRET)
    engine, api = copilot_app

    def remote(factory, cls, port):
        # An MCP app's session manager runs once, so each call serves a fresh app.
        current = {}

        def lifespan():
            current["app"] = factory(engine, store=STORE, token=TOKEN)
            return current["app"].router.lifespan_context(current["app"])

        return cls(
            f"http://127.0.0.1:{port}/mcp",
            TOKEN,
            http_client=lambda: httpx.AsyncClient(
                transport=httpx.ASGITransport(app=current["app"]),
                base_url=f"http://127.0.0.1:{port}",
            ),
            lifespan=lifespan,
        )

    return (
        engine,
        api,
        remote(create_shop_app, ShopClient, 8171),
        remote(create_carrier_app, CarrierClient, 8172),
    )


def tools(client):
    import anyio
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def listed():
        async with client.lifespan():
            async with client.http_client() as http:
                http.headers["Authorization"] = "Bearer " + client.token
                async with streamable_http_client(client.url, http_client=http) as (r, w, _):
                    async with ClientSession(r, w) as session:
                        await session.initialize()
                        return (await session.list_tools()).tools

    return {tool.name: tool.annotations for tool in anyio.run(listed)}


def approved_case(engine, api, *, confirm):
    say = chat(api, MANAGER)
    case_id = say("Investigate FR-10501")["cards"][0]["case_id"]
    drain(engine)
    proposal = api.get(f"/api/copilot/cases/{case_id}", headers=MANAGER).json()["cards"][2]
    review = api.post(
        f"/api/cases/{case_id}/review",
        headers=MANAGER,
        json={k: proposal[k] for k in ("generation", "proposal_id", "content_hash")}
        | {"decision": "approve"},
    ).json()
    operation = review["approval"]["operation_id"]
    if confirm:
        response = api.post(
            f"/api/cases/{case_id}/execute", headers=MANAGER, json={"operation_id": operation}
        )
        assert response.status_code == 202, response.text
    return case_id, operation


def replacements(engine):
    import sqlalchemy as sa

    from decisionops.store import schema as db

    with engine.connect() as c:
        return c.scalar(sa.select(sa.func.count()).select_from(db.replacement_orders))


def test_servers_offer_read_tools_and_token_gated_writes(platforms):
    _, _, shop, carrier = platforms
    offered = tools(shop)
    assert set(offered) == {
        "get_order",
        "get_stock",
        "create_replacement",
        "create_refund",
        "send_message",
    }
    assert offered["get_order"].readOnlyHint and offered["get_stock"].readOnlyHint
    assert not offered["create_replacement"].readOnlyHint
    assert set(tools(carrier)) == {"tracking_events", "file_claim"}


def test_mcp_reads_match_the_in_process_adapter(platforms):
    from decisionops.platforms.fictional import DemoCarrier, FictionalShop

    engine, _, shop, carrier = platforms
    with engine.connect() as c:
        local = FictionalShop(c, STORE).get_order("FR-10501")
        stock = FictionalShop(c, STORE).get_stock([local["lines"][0]["variant_id"]])
        shipment = c.exec_driver_sql(
            "SELECT shipment_id FROM commerce_delivery_parcels WHERE order_id=%s",
            (local["order_id"],),
        ).scalar()
        events = DemoCarrier(c, STORE).tracking_events(shipment)
    assert shop.get_order("FR-10501") == local and local["customer"]
    assert shop.get_stock([local["lines"][0]["variant_id"]]) == stock
    assert carrier.tracking_events(shipment) == events and events


def test_writes_without_a_valid_token_are_refused(platforms):
    from decisionops.platforms import tokens

    engine, api, shop, carrier = platforms
    case_id, operation = approved_case(engine, api, confirm=False)
    # Approval alone cannot mint a token: confirmation is a separate step.
    with engine.connect() as c, pytest.raises(tokens.WriteRefused, match="confirm"):
        tokens.mint_execution(c, STORE, case_id, operation)
    api.post(f"/api/cases/{case_id}/execute", headers=MANAGER, json={"operation_id": operation})
    with engine.connect() as c:
        valid = tokens.mint_execution(c, STORE, case_id, operation)
        forged = tokens.mint_execution(c, STORE, case_id, operation, key=b"x" * 40)
    claims = tokens.verify(valid, kind="execute")
    expired = tokens._sign({**claims, "exp": 1}, SECRET.encode())
    other_store = tokens._sign({**claims, "store": "other-store"}, SECRET.encode())
    other_hash = tokens._sign({**claims, "content_hash": "0" * 64}, SECRET.encode())
    for bad, reason in (
        ("not-a-token-at-all", "malformed"),
        (forged, "signature"),
        (expired, "expired"),
        (other_store, "another store"),
        (other_hash, "changed"),
    ):
        with pytest.raises(tokens.WriteRefused, match=reason):
            shop.create_replacement(bad)
    with pytest.raises(tokens.WriteRefused, match="action"):
        shop.create_refund(valid)  # The approved proposal is a replacement.
    with pytest.raises(tokens.WriteRefused):
        carrier.file_claim(valid)  # Wrong kind of token.
    assert replacements(engine) == 0


def test_a_confirmed_exact_proposal_creates_once_over_mcp(platforms):
    from decisionops.platforms import tokens

    engine, api, shop, _ = platforms
    case_id, operation = approved_case(engine, api, confirm=True)
    with engine.connect() as c:
        token = tokens.mint_execution(c, STORE, case_id, operation)
    first = shop.create_replacement(token)
    again = shop.create_replacement(token)
    assert first["operation_id"] == again["operation_id"] == operation
    assert replacements(engine) == 1


def test_message_and_claim_tokens_need_a_person_and_the_exact_content(platforms):
    from decisionops.platforms import tokens

    _, _, shop, carrier = platforms
    for actor in ("policy:3", "model-router", ""):
        with pytest.raises(tokens.WriteRefused, match="person"):
            tokens.mint_message(STORE, "CASE-1", "Hello", "r1", actor)
        with pytest.raises(tokens.WriteRefused, match="person"):
            tokens.mint_claim(STORE, "CASE-1", "a" * 64, actor)
    token = tokens.mint_message(STORE, "CASE-1", "The approved text", "r1", "copilot-manager")
    with pytest.raises(tokens.WriteRefused, match="differs"):
        shop.send_message(token, "Different text written later")
    claim = tokens.mint_claim(STORE, "CASE-1", "a" * 64, "copilot-manager")
    with pytest.raises(tokens.WriteRefused):
        shop.create_replacement(claim)  # A claim token never authorises a replacement.


def test_the_evidence_card_reads_through_mcp_when_configured(platforms, monkeypatch):
    from decisionops.platforms import client

    engine, api, shop, carrier = platforms
    say = chat(api, MANAGER)
    case_id = say("Investigate FR-10501")["cards"][0]["case_id"]
    drain(engine)
    local = api.get(f"/api/copilot/cases/{case_id}", headers=MANAGER).json()["cards"][1]
    calls = []

    def remote(name, cls):
        calls.append(name)
        return shop if name == "shop" else carrier

    monkeypatch.setenv("COMMERCE_PLATFORM_TRANSPORT", "mcp")
    monkeypatch.setattr(client, "_remote", remote)
    over_mcp = api.get(f"/api/copilot/cases/{case_id}", headers=MANAGER).json()["cards"][1]
    assert over_mcp == local and {"shop", "carrier"} <= set(calls)


def test_no_model_facing_module_can_mint_a_write_token():
    root = Path(__file__).resolve().parents[1] / "decisionops"
    minting = {"mint_execution", "mint_message", "mint_claim", "tokens"}
    for folder in ("chat", "llm", "agents"):
        for path in (root / folder).rglob("*.py"):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and "platforms" in node.module:
                    names = {alias.name for alias in node.names}
                    assert not names & minting, f"{path} imports {names & minting}"
