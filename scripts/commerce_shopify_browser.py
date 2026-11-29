"""Run the Shopify pilot browser acceptance against a disposable PostgreSQL schema.

Set COMMERCE_TEST_DATABASE_URL and install the locked Python and frontend dependencies.
Requires OpenSSL and Playwright Chromium (override via COMMERCE_BROWSER_PATH).
Builds and serves the actual pilot locally over HTTPS. Both Shopify legs are stubbed
at their outbound HTTP boundary. No Shopify credentials or remote services are used.
"""

import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
from threading import Thread
import time
from unittest.mock import patch
from urllib.parse import parse_qs
import urllib.request
from uuid import uuid4

from alembic import command
from alembic.config import Config
import httpx
import sqlalchemy as sa
from sqlalchemy.engine import make_url
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from decisionops.commerce import schema as db
from decisionops.commerce.api import create_app
from decisionops.commerce.database import database_engine
from decisionops.commerce.pilot_identity import bootstrap
from decisionops.commerce.shopify_transport import API_VERSION


SHOP = "acceptance-shop.myshopify.com"
ORDER = "gid://shopify/Order/12"
LINE = "gid://shopify/FulfillmentLineItem/34"
RETURN = "gid://shopify/Return/56"
APPROVER = "approver@example.test"
ACCESS_TOKEN = "fictional-local-shopify-access"


def collection(*items):
    return {"nodes": list(items), "pageInfo": {"hasNextPage": False}}


class ShopifyStub:
    """Accept a create, lose its response, and expose it on the third history read."""

    def __init__(self, engine, env):
        self.engine = engine
        self.env = env
        self.creates = 0
        self.history_reads = 0
        self.record = None
        self.snapshot = {
            "id": ORDER, "name": "#12", "test": True, "cancelledAt": None,
            "updatedAt": datetime.now(timezone.utc).isoformat(),
            "fulfillments": [{
                "id": "gid://shopify/Fulfillment/78", "status": "SUCCESS",
                "deliveredAt": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
                "fulfillmentLineItems": collection({
                    "id": LINE, "quantity": 1,
                    "lineItem": {"id": "gid://shopify/LineItem/90", "title": "Blue tote", "sku": "tote"},
                }),
            }],
        }

    def handle(self, request):
        assert request.method == "POST" and request.url.scheme == "https" and request.url.host == SHOP
        if request.url.path == "/admin/oauth/access_token":
            assert parse_qs(request.content.decode()) == {
                "client_id": [self.env["COMMERCE_SHOPIFY_CLIENT_ID"]],
                "client_secret": [self.env["COMMERCE_SHOPIFY_CLIENT_SECRET"]],
                "code": ["local-shopify-code"], "expiring": ["1"],
            }, "Unexpected Shopify token exchange"
            return httpx.Response(200, json={
                "scope": "read_orders,read_returns,write_returns", "access_token": ACCESS_TOKEN,
                "refresh_token": "fictional-local-shopify-refresh", "expires_in": 86400,
                "refresh_token_expires_in": 2592000,
            })

        assert request.url.path == f"/admin/api/{API_VERSION}/graphql.json"
        assert request.headers.get("X-Shopify-Access-Token") == ACCESS_TOKEN
        payload = json.loads(request.content)
        operation = re.match(r"\s*(?:query|mutation) (\w+)", payload["query"])[1]
        variables = payload["variables"]
        if operation == "PilotShop":
            data = {"shop": {"id": "gid://shopify/Shop/1", "myshopifyDomain": SHOP}}
        elif operation == "PilotOrders":
            data = {"orders": collection({"id": ORDER, "test": True})}
        elif operation == "PilotOrder":
            assert variables == {"id": ORDER}
            data = {"order": self.snapshot}
        elif operation == "PilotReturnable":
            assert variables == {"id": ORDER}
            data = {"returnableFulfillments": collection({
                "returnableFulfillmentLineItems": collection({"fulfillmentLineItem": {"id": LINE}, "quantity": 1}),
            })}
        elif operation == "PilotReturnCreate":
            self.creates += 1
            self.accept(variables["input"])
            raise httpx.ReadTimeout("Simulated response loss after acceptance", request=request)
        elif operation == "PilotOrderReturns":
            assert variables == {"id": ORDER, "after": None}
            self.history_reads += 1
            history = collection(self.record) if self.record and self.history_reads >= 3 else collection()
            data = {"order": {"id": ORDER, "test": True, "returns": history}}
        else:
            raise AssertionError(f"Unexpected Shopify GraphQL operation {operation}")
        return httpx.Response(200, headers={"X-Shopify-API-Version": API_VERSION}, json={"data": data})

    def accept(self, request):
        cases = db.shopify_cases
        with self.engine.connect() as connection:
            dispatch = connection.execute(sa.select(
                cases.c.status, cases.c.dispatch_marker, cases.c.approved_by, cases.c.confirmed_by,
            )).one()
        assert dispatch.status == "pending" and dispatch.dispatch_marker, "Create ran before its durable dispatch claim"
        assert dispatch.approved_by == dispatch.confirmed_by and dispatch.approved_by, "Create ran without manager approval"
        assert request == {"orderId": ORDER, "returnLineItems": [{
            "fulfillmentLineItemId": LINE, "quantity": 1, "returnReasonNote": dispatch.dispatch_marker,
        }]}, "Unexpected Shopify return mutation payload"
        self.record = {"id": RETURN, "status": "OPEN", "order": {"id": ORDER}, "returnLineItems": collection({
            "__typename": "ReturnLineItem", "quantity": 1, "fulfillmentLineItem": {"id": LINE},
            "returnReasonNote": dispatch.dispatch_marker,
        })}

    def verify(self):
        assert self.creates == 1, "Expected exactly one Shopify create after confirmation and replay"
        assert self.history_reads == 3, "Expected read-back after create, confirmation replay, and explicit reconciliation"
        with self.engine.connect() as connection:
            case = connection.execute(sa.select(db.shopify_cases)).one()
            roles = connection.execute(sa.select(db.pilot_memberships.c.role, db.pilot_users.c.email)
                                       .select_from(db.pilot_memberships.join(db.pilot_users))).all()
        assert set(roles) == {("approver", APPROVER), ("staff", "agent@example.test")}
        assert (case.status, case.order_id, case.fulfillment_line_id, case.quantity, case.external_return_id) == (
            "verified", ORDER, LINE, 1, RETURN,
        ), "Expected one verified return in PostgreSQL"


def run_browser(engine, scratch):
    web_dist = scratch / "dist"
    subprocess.run(["npm", "--prefix", "frontend", "run", "build", "--", "--outDir", str(web_dist), "--emptyOutDir"],
                   cwd=ROOT, check=True, timeout=120)
    key, cert = scratch / "key.pem", scratch / "cert.pem"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(key), "-out", str(cert),
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=30)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        origin = f"https://127.0.0.1:{port}"
        env = {
            "COMMERCE_PILOT_ORIGIN": origin, "COMMERCE_WEB_URL": origin, "COMMERCE_WEB_DIST": str(web_dist),
            "COMMERCE_SHOPIFY_LOCAL_BROWSER": "1", "COMMERCE_SHOPIFY_DEV_SHOPS": SHOP,
            "COMMERCE_SHOPIFY_CLIENT_ID": "fictional-local-shopify-app",
            "COMMERCE_SHOPIFY_CLIENT_SECRET": secrets.token_urlsafe(32),
            "COMMERCE_SHOPIFY_TOKEN_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
            "COMMERCE_SHOPIFY_LOCAL_APPROVER_PASSWORD": secrets.token_urlsafe(24),
            "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
        }
        bootstrap(engine, "acceptance-shop", "Local acceptance shop", APPROVER,
                  env["COMMERCE_SHOPIFY_LOCAL_APPROVER_PASSWORD"])
        stub = ShopifyStub(engine, env)
        transport = httpx.MockTransport(stub.handle)
        client = httpx.Client
        with patch.dict(os.environ, env), patch("httpx.Client", side_effect=lambda **kwargs: client(transport=transport, **kwargs)):
            server = uvicorn.Server(uvicorn.Config(
                create_app(engine), host="127.0.0.1", port=port, access_log=False,
                ssl_keyfile=str(key), ssl_certfile=str(cert),
            ))
            thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 15
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.05)
                if not server.started:
                    raise RuntimeError("The Shopify pilot server did not start")
                tls = ssl.create_default_context(cafile=str(cert))
                with urllib.request.urlopen(origin + "/health", context=tls, timeout=10) as response:
                    assert json.load(response) == {"status": "ready", "mode": "shopify_development_pilot"}
                print(f"Shopify pilot acceptance at {origin}/pilot (fixture lifetime only)", flush=True)
                subprocess.run([
                    "npx", "--no-install", "playwright", "test", "--config", "playwright.customer.config.ts",
                    "--reporter=list", "--output", str(scratch / "playwright"), "shopify-pilot-local.spec.ts",
                ], cwd=ROOT / "frontend", check=True, timeout=120)
                stub.verify()
            finally:
                server.should_exit = True
                thread.join(timeout=15)
                if thread.is_alive():
                    raise RuntimeError("The Shopify pilot server did not stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        parser.error("Set disposable COMMERCE_TEST_DATABASE_URL")
    schema = "shopify_browser_" + uuid4().hex
    admin = database_engine(url)
    scoped = make_url(url).update_query_dict({"options": "-csearch_path=" + schema})
    engine = database_engine(scoped)
    try:
        with admin.begin() as connection:
            connection.exec_driver_sql("CREATE SCHEMA " + schema)
        config = Config(str(ROOT / "alembic.ini"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        with tempfile.TemporaryDirectory(prefix="shopify-pilot-browser-") as path:
            run_browser(engine, Path(path))
    finally:
        engine.dispose()
        try:
            with admin.begin() as connection:
                connection.exec_driver_sql("DROP SCHEMA IF EXISTS " + schema + " CASCADE")
        finally:
            admin.dispose()
    print(json.dumps({"browser": "passed", "shopify_stub_creates": 1, "verified_returns": 1}))


if __name__ == "__main__":
    main()
