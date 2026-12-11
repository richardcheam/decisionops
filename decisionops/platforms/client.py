"""Reach the shop and carrier ports in-process or through their MCP servers.

`shop(connection, store)` and `carrier(connection, store)` return objects with the same
methods either way, chosen by config/platforms.toml (or COMMERCE_PLATFORM_TRANSPORT).
Over MCP, write tools are refused unless their token verifies on the server.
"""

import os
import tomllib
from functools import lru_cache
from pathlib import Path

from decisionops.platforms.tokens import WriteRefused

CONFIG = (
    Path(__file__).resolve().parents[2] / "config/platforms.toml"
)  # listed in decisionops/runtime_config.py


@lru_cache(maxsize=1)
def settings():
    with CONFIG.open("rb") as handle:
        return tomllib.load(handle)


def transport(name):
    return os.environ.get("COMMERCE_PLATFORM_TRANSPORT") or settings()[name]["transport"]


class MCPPlatform:
    """A synchronous MCP client for one platform server.

    `http_client` and `lifespan` let tests serve an app in-process; in production the
    client opens a short HTTP session per call to the configured URL.
    """

    def __init__(self, url, token, *, http_client=None, lifespan=None):
        if not token:
            raise ValueError("Configure the platform MCP token")
        self.url, self.token = url, token
        self.http_client, self.lifespan = http_client, lifespan

    async def _call(self, tool, arguments):
        import contextlib

        import httpx
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        async with contextlib.AsyncExitStack() as stack:
            if self.lifespan is not None:
                await stack.enter_async_context(self.lifespan())
            client = self.http_client() if self.http_client else httpx.AsyncClient(timeout=10)
            client = await stack.enter_async_context(client)
            client.headers["Authorization"] = "Bearer " + self.token
            read, write, _ = await stack.enter_async_context(
                streamable_http_client(self.url, http_client=client)
            )
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            result = await session.call_tool(tool, arguments)
        if result.isError:
            text = " ".join(getattr(part, "text", "") for part in result.content)
            raise WriteRefused(text.strip() or f"{tool} failed")
        return result.structuredContent

    def call(self, tool, **arguments):
        import anyio

        return anyio.run(self._call, tool, arguments)


class ShopClient(MCPPlatform):
    def get_order(self, number):
        return self.call("get_order", order=number)["order"]

    def get_stock(self, variants):
        return self.call("get_stock", variants=list(variants))["available"]

    def create_replacement(self, token):
        return self.call("create_replacement", write_token=token)

    def create_refund(self, token):
        return self.call("create_refund", write_token=token)

    def send_message(self, token, text):
        return self.call("send_message", write_token=token, text=text)


class CarrierClient(MCPPlatform):
    def tracking_events(self, shipment_id):
        return self.call("tracking_events", shipment_id=shipment_id)["events"]

    def proof_of_delivery(self, shipment_id):
        return self.call("proof_of_delivery", shipment_id=shipment_id)["proof"]

    def file_claim(self, token):
        return self.call("file_claim", write_token=token)


def _remote(name, cls):
    config = settings()[name]
    return cls(config["url"], os.environ.get(config["token_env"], ""))


def shop(connection, store):
    if transport("shop") == "mcp":
        return _remote("shop", ShopClient)
    from decisionops.platforms.fictional import FictionalShop

    return FictionalShop(connection, store)


def carrier(connection, store):
    if transport("carrier") == "mcp":
        return _remote("carrier", CarrierClient)
    from decisionops.platforms.fictional import DemoCarrier

    return DemoCarrier(connection, store)
