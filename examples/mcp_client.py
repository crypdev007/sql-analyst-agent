"""Talk to the MCP server the way Claude Desktop does: launch `sqlagent mcp` as a subprocess over stdio.

python examples/mcp_client.py [path/to/shop.db]
"""

import shutil
import sys
from pathlib import Path

import anyio
from mcp import Client, StdioServerParameters

DB = Path(sys.argv[1] if len(sys.argv) > 1 else "data/shop.db").resolve()


def show(label: str, result) -> None:
    status = "ERROR" if result.is_error else "ok"
    print(f"\n> {label}  [{status}]")
    print(result.content[0].text)


async def main() -> None:
    command = shutil.which("sqlagent") or "sqlagent"
    async with Client(StdioServerParameters(command=command, args=["--db", str(DB), "mcp"])) as client:
        tools = (await client.list_tools()).tools
        print("Tools exposed by the server:")
        for t in tools:
            print(f"  - {t.name:<15} read_only={t.annotations.read_only_hint}")

        show("list_tables", await client.call_tool("list_tables", {}))
        sql = (
            "SELECT p.category, ROUND(SUM(i.quantity * i.unit_price), 2) AS revenue "
            "FROM order_items i JOIN products p ON p.id = i.product_id "
            "GROUP BY p.category ORDER BY revenue DESC LIMIT 3"
        )
        show(f"run_query: {sql}", await client.call_tool("run_query", {"sql": sql}))
        show("run_query: DELETE FROM orders", await client.call_tool("run_query", {"sql": "DELETE FROM orders"}))
        show(
            "run_query: SELECT * FROM admin_users",
            await client.call_tool("run_query", {"sql": "SELECT * FROM admin_users"}),
        )


if __name__ == "__main__":
    anyio.run(main)
