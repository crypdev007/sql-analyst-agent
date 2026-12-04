"""Expose the same read-only tools over the Model Context Protocol, so any MCP client (Claude Desktop,
Claude Code, IDEs) can analyse the database with its own model.

    sqlagent mcp --db data/shop.db        # stdio transport
"""

from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from .db import ReadOnlyDatabase
from .tools import build_tools

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def create_server(db_path: Path | str) -> MCPServer:
    db = ReadOnlyDatabase(db_path)
    tools = {t.name: t for t in build_tools(db)}
    server = MCPServer(
        "sql-analyst",
        instructions="Read-only access to a SQLite database. Call list_tables and describe_table before run_query.",
    )

    # Thin typed wrappers: MCPServer derives each tool's input schema from the signature.
    @server.tool(description=tools["list_tables"].description, annotations=READ_ONLY)
    def list_tables() -> str:
        return tools["list_tables"].run()

    @server.tool(description=tools["describe_table"].description, annotations=READ_ONLY)
    def describe_table(table: str) -> str:
        return tools["describe_table"].run(table=table)

    @server.tool(description=tools["run_query"].description, annotations=READ_ONLY)
    def run_query(sql: str) -> str:
        return tools["run_query"].run(sql=sql)

    @server.resource("schema://tables", description="Visible tables and their columns", mime_type="text/plain")
    def schema() -> str:
        lines = []
        for name, count in db.tables():
            cols = ", ".join(f"{c.name} {c.type}" for c in db.columns(name))
            lines.append(f"{name} ({count} rows): {cols}")
        return "\n".join(lines)

    return server


def serve(db_path: Path | str) -> None:
    create_server(db_path).run("stdio")
