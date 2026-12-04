import json

import anyio
from mcp.client import Client

from sqlagent.mcp_server import create_server


def test_mcp_server_end_to_end(db_path):
    async def scenario():
        async with Client(create_server(db_path)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert set(tools) == {"list_tables", "describe_table", "run_query"}
            assert all(t.annotations.read_only_hint for t in tools.values())
            assert tools["run_query"].input_schema["required"] == ["sql"]

            ok = await client.call_tool("run_query", {"sql": "SELECT COUNT(*) AS n FROM customers"})
            assert not ok.is_error and json.loads(ok.content[0].text)["rows"] == [[400]]

            blocked = await client.call_tool("run_query", {"sql": "DROP TABLE customers"})
            assert "Not allowed" in blocked.content[0].text

            hidden = await client.call_tool("describe_table", {"table": "admin_users"})
            assert "Unknown table" in hidden.content[0].text

            schema = (await client.read_resource("schema://tables")).contents[0].text
            assert "orders" in schema and "admin_users" not in schema

    anyio.run(scenario)
