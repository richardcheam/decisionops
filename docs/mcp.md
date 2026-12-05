# Read-only staff MCP

DecisionOps exposes a local MCP endpoint for staff reads. A token belongs to the
store configured for that server. The server uses read-only PostgreSQL
transactions. There is no tool to approve, create, send messages, or start a run.

With a migrated fictional database and `COMMERCE_DATABASE_URL` already set:

```bash
export COMMERCE_STORE_ID=demo-store
read -rsp 'Staff MCP token: ' COMMERCE_MCP_STAFF_TOKEN
export COMMERCE_MCP_STAFF_TOKEN
uv run --locked --group commerce --group commerce-mcp uvicorn decisionops.mcp.server:create_app --factory --host 127.0.0.1 --port 8765
```

Generate a local token with at least 24 unbroken ASCII characters and supply the
same value in the client. A VS Code MCP configuration can reference the token from
the client's environment:

```json
{
  "servers": {
    "decisionops": {
      "type": "http",
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer ${env:COMMERCE_MCP_STAFF_TOKEN}"
      }
    }
  }
}
```

Start with `get_weekly_report` or `get_queue`. Use a displayed order number from the
queue to call `get_case`, `get_timeline`, `list_conditions`, or `get_run`. Use
`find_cases` for customer names or queue status. An order with multiple cases must
be disambiguated in the regular staff workspace. A missing or out-of-store order
returns no record.

The transport is the official Python SDK's Streamable HTTP endpoint. [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk/tree/v1.30.0)

`search_policy` reads clauses for the staff token's store. Pass a standalone
question, optionally a language (`en` or `fr`) and a displayed order number.
An exact order limits the search to that case's policy date and version. The
tool returns clause IDs and source text, or an empty citation list.
