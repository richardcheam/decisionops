"""MCP servers for the fictional platforms: `maison-paris-shop` and `demo-carrier`.

Reads are annotated read-only and run in read-only transactions. Write tools take a
short-lived write token that DecisionOps signs only after a person (or the approval
policy, after its undo window) approved and separately confirmed the exact proposal.
The server verifies the token and re-checks the database before it acts; a call without
a valid token is refused. Run with `python -m decisionops.mcp.platforms shop|carrier`.
"""

import argparse
import os
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from decisionops.mcp.server import StaffToken
from decisionops.platforms.fictional import DemoCarrier, FictionalShop
from decisionops.store.database import database_engine

OrderNumber = Annotated[str, Field(pattern=r"^#?FR-\d{5}$")]
Variant = Annotated[str, Field(min_length=1, max_length=80)]
Identifier = Annotated[str, Field(min_length=1, max_length=128)]
WriteToken = Annotated[str, Field(min_length=16, max_length=4096)]
Message = Annotated[str, Field(min_length=1, max_length=2000)]

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True)


def _settings(engine, store, token):
    token = token or os.environ.get("COMMERCE_PLATFORM_MCP_TOKEN", "")
    if len(token) < 24 or not token.isascii() or any(ch.isspace() for ch in token):
        raise ValueError("Configure a platform token of at least 24 unbroken ASCII characters")
    store = store or os.environ.get("COMMERCE_STORE_ID")
    if not store:
        raise ValueError("Configure the store served by this platform")
    return (engine if engine is not None else database_engine()), store, token


def _runner(engine, store, adapter):
    def read(name, *args):
        with engine.begin() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            connection.exec_driver_sql("SET LOCAL statement_timeout='5s'")
            return getattr(adapter(connection, store), name)(*args)

    def write(name, *args):
        with engine.begin() as connection:
            connection.exec_driver_sql("SET LOCAL statement_timeout='10s'")
            return getattr(adapter(connection, store), name)(*args)

    return read, write


def create_shop_app(engine=None, *, store=None, token=None):
    engine, store, token = _settings(engine, store, token)
    read, write = _runner(engine, store, FictionalShop)
    server = FastMCP("maison-paris-shop", json_response=True, stateless_http=True)

    @server.tool(annotations=READ, structured_output=True)
    def get_order(order: OrderNumber) -> dict[str, Any]:
        """Read an order: customer, contact email, currency and lines with unit prices."""
        return {"order": read("get_order", order)}

    @server.tool(annotations=READ, structured_output=True)
    def get_stock(
        variants: Annotated[list[Variant], Field(min_length=1, max_length=20)],
    ) -> dict[str, Any]:
        """Read available units (on hand minus reserved) for product variants."""
        return {"available": read("get_stock", variants)}

    @server.tool(annotations=WRITE, structured_output=True)
    def create_replacement(write_token: WriteToken) -> dict[str, Any]:
        """Create the approved and confirmed replacement. Needs a DecisionOps write token."""
        return write("create_replacement", write_token)

    @server.tool(annotations=WRITE, structured_output=True)
    def create_refund(write_token: WriteToken) -> dict[str, Any]:
        """Create the approved and confirmed refund. Needs a DecisionOps write token."""
        return write("create_refund", write_token)

    @server.tool(annotations=WRITE, structured_output=True)
    def send_message(write_token: WriteToken, text: Message) -> dict[str, Any]:
        """Send the exact text a person approved to the customer. Needs a write token."""
        return write("send_message", write_token, text)

    return _app(server, token)


def _app(server, token):
    app = server.streamable_http_app()
    app.add_middleware(StaffToken, token=token)
    return app


def create_carrier_app(engine=None, *, store=None, token=None):
    engine, store, token = _settings(engine, store, token)
    read, write = _runner(engine, store, DemoCarrier)
    server = FastMCP("demo-carrier", json_response=True, stateless_http=True)

    @server.tool(annotations=READ, structured_output=True)
    def tracking_events(shipment_id: Identifier) -> dict[str, Any]:
        """Read verified carrier tracking events for a shipment, oldest first."""
        return {"events": read("tracking_events", shipment_id)}

    @server.tool(annotations=READ, structured_output=True)
    def proof_of_delivery(shipment_id: Identifier) -> dict[str, Any]:
        """Read the carrier's proof of delivery: photo, signature and location (or none)."""
        return {"proof": read("proof_of_delivery", shipment_id)}

    @server.tool(annotations=WRITE, structured_output=True)
    def file_claim(write_token: WriteToken) -> dict[str, Any]:
        """File the claim draft a person approved. Needs a DecisionOps write token."""
        return write("file_claim", write_token)

    return _app(server, token)


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=("shop", "carrier"))
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    factory = create_shop_app if args.platform == "shop" else create_carrier_app
    app = factory()
    port = args.port or (8171 if args.platform == "shop" else 8172)
    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
