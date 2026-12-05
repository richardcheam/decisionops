"""A loopback Streamable HTTP service with authenticated, read-only staff tools."""

import hmac
import os
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from decisionops.chat.staff_reads import StaffReads
from decisionops.store.database import database_engine

DisplayOrder = Annotated[str, Field(pattern=r"^#?FR-\d{5}$")]
SearchTerm = Annotated[str, Field(min_length=1, max_length=80)]


class StaffToken:
    def __init__(self, app, token):
        self.app, self.expected = app, ("Bearer " + token).encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            authorization = Headers(scope=scope).get("authorization", "").encode()
            if not hmac.compare_digest(self.expected, authorization):
                denial = JSONResponse(
                    {"detail": "Staff token required"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                return await denial(scope, receive, send)
        return await self.app(scope, receive, send)


def create_app(engine=None, *, store=None, token=None):
    token = token or os.environ.get("COMMERCE_MCP_STAFF_TOKEN", "")
    if len(token) < 24 or not token.isascii() or any(ch.isspace() for ch in token):
        raise ValueError("Configure a staff token of at least 24 unbroken ASCII characters")
    store = store or os.environ.get("COMMERCE_STORE_ID")
    if not store:
        raise ValueError("Configure the store served by this staff token")
    engine = engine if engine is not None else database_engine()
    server = FastMCP("DecisionOps staff", json_response=True, stateless_http=True)
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    def consult(name, *args, **kwargs):
        with engine.begin() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            connection.exec_driver_sql("SET LOCAL statement_timeout='5s'")
            return getattr(StaffReads(connection, store), name)(*args, **kwargs)

    @server.tool(annotations=read_only, structured_output=True)
    def get_case(order: DisplayOrder) -> dict[str, Any]:
        """Read a case by displayed order number."""
        return consult("get_case", order)

    @server.tool(annotations=read_only, structured_output=True)
    def find_cases(query: SearchTerm) -> dict[str, Any]:
        """Find cases for a displayed order, customer name or queue status."""
        return consult("find_cases", query)

    @server.tool(annotations=read_only, structured_output=True)
    def get_queue() -> dict[str, Any]:
        """Read recent delivery exceptions for this store."""
        return consult("get_queue")

    @server.tool(annotations=read_only, structured_output=True)
    def get_weekly_report() -> dict[str, Any]:
        """Read weekly delivery totals for this store in Paris time."""
        return consult("get_weekly_report")

    @server.tool(annotations=read_only, structured_output=True)
    def get_timeline(order: DisplayOrder) -> dict[str, Any]:
        """Read verified carrier events for a single order."""
        return consult("get_timeline", order)

    @server.tool(annotations=read_only, structured_output=True)
    def list_conditions(order: DisplayOrder) -> dict[str, Any]:
        """List checked and missing conditions for a single case."""
        return consult("list_conditions", order)

    @server.tool(annotations=read_only, structured_output=True)
    def get_run(order: DisplayOrder) -> dict[str, Any]:
        """Read the latest investigation for a single listed order."""
        return consult("get_run", order)

    @server.tool(annotations=read_only, structured_output=True)
    def search_policy(
        query: SearchTerm,
        language: Literal["en", "fr"] | None = None,
        order: DisplayOrder | None = None,
    ) -> dict[str, Any]:
        """Find policy clauses for this store and optional case date."""
        return consult("search_policy", query, language=language, order=order)

    app = server.streamable_http_app()
    app.add_middleware(StaffToken, token=token)
    return app
