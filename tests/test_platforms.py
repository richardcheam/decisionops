"""Shop and carrier ports over MCP: reads, and writes gated by verified tokens."""

import ast
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa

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
    offered_carrier = tools(carrier)
    assert set(offered_carrier) == {"tracking_events", "proof_of_delivery", "file_claim"}
    assert offered_carrier["proof_of_delivery"].readOnlyHint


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


def _jpeg(color):
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.new("RGB", (80, 60), color).save(out, "JPEG")
    return out.getvalue()


def _seed_proof(engine, shipment, **values):
    import datetime as dt

    with engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO commerce_carrier_proofs (id, shipment_id, delivered_at, photo, signature,"
                " latitude, longitude, location_label) VALUES (:id, :s, :d, :p, :g, :la, :lo, :lab)"
            ),
            {
                "id": "POD-" + shipment,
                "s": shipment,
                "d": dt.datetime(2026, 11, 20, 14, 5, tzinfo=dt.timezone.utc),
                "p": values.get("photo"),
                "g": values.get("signature"),
                "la": 45.76,
                "lo": 4.83,
                "lab": "Front door, 12 rue Fictive, Lyon",
            },
        )


def test_proof_of_delivery_over_mcp_equals_in_process_and_imports_as_carrier_source(platforms):
    import base64

    from decisionops.agents import image_reading
    from decisionops.platforms.fictional import DemoCarrier
    from decisionops.store import schema as db

    engine, _, _, carrier = platforms
    with engine.connect() as c:
        cases = c.execute(
            sa.text(
                "SELECT id, request->>'shipment_id' FROM commerce_cases WHERE request ? 'shipment_id'"
            )
        ).all()
    case_id, shipment = next((a, b) for a, b in cases if b)
    assert carrier.proof_of_delivery(shipment) is None
    _seed_proof(engine, shipment, photo=_jpeg("tan"), signature=_jpeg("white"))
    with engine.connect() as c:
        local = DemoCarrier(c, STORE).proof_of_delivery(shipment)
    assert carrier.proof_of_delivery(shipment) == local
    assert local["location"]["label"].startswith("Front door")
    assert base64.b64decode(local["photo"])[:3] == b"\xff\xd8\xff"

    image_reading._no_proof.clear()
    assert case_id in image_reading.import_carrier_proofs(
        engine, STORE, carrier_factory=lambda connection, store: carrier, limit=50
    )
    again = image_reading.import_carrier_proofs(
        engine, STORE, carrier_factory=lambda connection, store: carrier, limit=50
    )
    assert case_id not in again
    with engine.connect() as c:
        rows = c.execute(
            sa.select(
                db.evidence_images.c.source,
                db.evidence_images.c.kind,
                db.evidence_images.c.report_ref,
            ).where(db.evidence_images.c.case_id == case_id)
        ).all()
    assert sorted((r[0], r[1]) for r in rows) == [
        ("carrier", "proof_of_delivery"),
        ("carrier", "signature"),
    ]
    assert {r[2] for r in rows} == {shipment}

    class Vision:
        model = "fake-vision"

        def extract_image_json(self, instruction, features, image, schema):
            return {
                "findings": [
                    {
                        "field": "signature_present",
                        "value": True,
                        "confidence": 0.9,
                        "region": {"left": 0.1, "top": 0.1, "right": 0.9, "bottom": 0.9},
                    }
                ]
            }

    image_reading._failed.clear()
    assert len(image_reading.read_pending(engine, STORE, Vision(), limit=50)) >= 2
    from decisionops.chat.copilot import _findings

    with engine.connect() as c:
        shown = _findings(c, case_id)
    assert {f["source"] for f in shown} >= {
        "Carrier photo (proof of delivery)",
        "Carrier photo (signature)",
        "Carrier proof of delivery",
    }
    assert any(
        f["label"] == "carrier record" and f["value"].startswith("Front door") for f in shown
    )


def test_contact_email_is_part_of_the_shop_contract_and_reaches_the_orders_table(platforms):
    """The shop server returns it over MCP and the sync writes it, only where it was empty."""
    from decisionops.platforms.contact_sync import sync_contact_emails

    engine, _, shop, _ = platforms
    with engine.begin() as c:
        order = c.exec_driver_sql(
            "SELECT id FROM orders WHERE display_number='#FR-10501' AND store_id=%s", (STORE,)
        ).scalar()
        c.exec_driver_sql(
            "UPDATE orders SET contact_email='Guest@Example.com' WHERE id=%s", (order,)
        )
        has_case = c.exec_driver_sql(
            "SELECT count(*) FROM commerce_cases WHERE order_id=%s", (order,)
        ).scalar()
    assert has_case, "the demo seed opens a case for this order"
    assert shop.get_order("FR-10501")["contact_email"] == "Guest@Example.com"  # over MCP
    # The platform (committed) has the email; the local copy is empty and uncommitted.
    with engine.connect() as c:
        tx = c.begin()
        c.exec_driver_sql("UPDATE orders SET contact_email=NULL WHERE id=%s", (order,))
        c.exec_driver_sql("SET LOCAL session_replication_role = replica")
        c.exec_driver_sql("DELETE FROM commerce_customer_orders WHERE order_id=%s", (order,))
        assert sync_contact_emails(c, STORE, shop=shop) == 1
        assert (
            c.exec_driver_sql("SELECT contact_email FROM orders WHERE id=%s", (order,)).scalar()
            == "Guest@Example.com"
        )
        assert sync_contact_emails(c, STORE, shop=shop) == 0  # nothing empty is left
        tx.rollback()


def test_a_shop_without_an_email_or_down_leaves_the_order_unknown():
    from decisionops.platforms.contact_sync import sync_contact_emails

    class Rows:
        def execute(self, *a, **k):
            class R:
                def all(self):
                    return [("O1", "#FR-1")]

            return R()

    class NoEmail:
        def get_order(self, number):
            return {"contact_email": None}

    class Down:
        def get_order(self, number):
            raise ConnectionError("unreachable")

    assert sync_contact_emails(Rows(), "s", shop=NoEmail()) == 0
    assert sync_contact_emails(Rows(), "s", shop=Down()) == 0
