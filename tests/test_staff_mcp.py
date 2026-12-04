import asyncio
import os

import httpx
import pytest


def test_mcp_scope_and_read_only_manifest():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")

    from decisionops.mcp.server import create_app

    from evals.database import isolated_schema
    from decisionops.store.portfolio_seed import seed
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def verify(app, store_has_data):
        token = "fictional-test-token-with-sufficient-length"
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765"
            ) as client:
                assert (
                    await client.post("/mcp", headers={"Authorization": "Bearer wrong"})
                ).status_code == 401
                client.headers["Authorization"] = f"Bearer {token}"
                async with streamable_http_client(
                    "http://127.0.0.1:8765/mcp", http_client=client
                ) as (
                    read,
                    write,
                    _,
                ):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        tools = (await session.list_tools()).tools
                        assert {tool.name for tool in tools} == {
                            "get_case",
                            "find_cases",
                            "get_queue",
                            "get_weekly_report",
                            "get_timeline",
                            "list_conditions",
                            "get_run",
                            "search_policy",
                        }
                        assert all(
                            tool.annotations and tool.annotations.readOnlyHint for tool in tools
                        )
                        queue = await session.call_tool("get_queue")
                        assert not queue.isError
                        assert bool(queue.structuredContent["total"]) == store_has_data
                        for tool, arguments in (
                            ("get_case", {"order": "#FR-10482"}),
                            ("get_timeline", {"order": "#FR-10482"}),
                            ("list_conditions", {"order": "#FR-10482"}),
                            ("get_run", {"order": "#FR-10482"}),
                            ("find_cases", {"query": "#FR-10482"}),
                            ("get_weekly_report", {}),
                            (
                                "search_policy",
                                {"query": "confirmed loss replacement", "language": "en"},
                            ),
                        ):
                            response = await session.call_tool(tool, arguments)
                            assert not response.isError, tool
                            if not store_has_data and tool == "find_cases":
                                assert response.structuredContent["cases"] == []
                            if tool == "search_policy":
                                assert (
                                    bool(response.structuredContent["citations"]) == store_has_data
                                )
                            if not store_has_data and tool == "get_case":
                                assert "order" not in response.structuredContent
                        assert (await session.call_tool("approve", {"order": "#FR-10482"})).isError

    with isolated_schema(url) as engine:
        seed(engine, compact=True)
        for store, expected in (("demo-store", True), ("foreign-store", False)):
            asyncio.run(
                verify(
                    create_app(
                        engine, store=store, token="fictional-test-token-with-sufficient-length"
                    ),
                    expected,
                )
            )


def test_policy_source_requires_staff_and_exact_store():
    url = os.environ.get("COMMERCE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL")

    from fastapi.testclient import TestClient

    from decisionops.api.app import create_app
    from decisionops.store.portfolio_seed import seed
    from evals.database import isolated_schema

    password = "fictional-test-password"
    href = "/api/policies/v2/demo-store.en.v100.replacement.3.1"
    with isolated_schema(url) as engine:
        seed(engine, compact=True)
        for store, expected in (("demo-store", 200), ("foreign-store", 404)):
            with TestClient(
                create_app(engine, store_id=store, username="staff", password=password)
            ) as client:
                assert client.get(href).status_code == 401
                result = client.get(href, auth=("staff", password))
                assert result.status_code == expected
                if expected == 200:
                    assert "current carrier evidence" in result.text
