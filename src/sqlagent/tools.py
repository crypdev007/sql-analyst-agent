"""The agent's tools. One definition serves both the built-in agent and the MCP server.

Every tool returns a string: results are compact JSON, and errors come back as text the model can act on
(fix its SQL, pick another table) instead of crashing the loop.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .db import QueryError, QueryResult, ReadOnlyDatabase


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    run: Callable[..., str]


def _result_json(result: QueryResult) -> str:
    payload: dict[str, Any] = {
        "columns": result.columns,
        "rows": [list(r) for r in result.rows],
        "row_count": len(result.rows),
    }
    if result.truncated:
        payload["note"] = f"Truncated to {len(result.rows)} rows. Aggregate or add LIMIT for exact results."
    return json.dumps(payload, ensure_ascii=False, default=str)


def build_tools(db: ReadOnlyDatabase) -> list[Tool]:
    def list_tables() -> str:
        return json.dumps([{"table": name, "rows": count} for name, count in db.tables()])

    def describe_table(table: str) -> str:
        try:
            columns = [
                {"name": c.name, "type": c.type, **({"primary_key": True} if c.primary_key else {}),
                 **({"references": c.references} if c.references else {})}
                for c in db.columns(table)
            ]  # fmt: skip
            sample = db.sample(table)
        except QueryError as e:
            return f"Error: {e}"
        return json.dumps(
            {"table": table, "columns": columns, "sample_rows": [list(r) for r in sample.rows]},
            ensure_ascii=False,
            default=str,
        )

    def run_query(sql: str) -> str:
        try:
            return _result_json(db.query(sql))
        except QueryError as e:
            return f"Error: {e}"

    return [
        Tool(
            name="list_tables",
            description="List the tables in the database with their row counts. Call this first.",
            input_schema={"type": "object", "properties": {}},
            run=list_tables,
        ),
        Tool(
            name="describe_table",
            description="Show a table's columns (types, primary and foreign keys) and 3 sample rows.",
            input_schema={
                "type": "object",
                "properties": {"table": {"type": "string", "description": "Table name from list_tables"}},
                "required": ["table"],
            },
            run=describe_table,
        ),
        Tool(
            name="run_query",
            description=(
                "Run one read-only SQLite SELECT query and return the rows as JSON "
                f"(at most {db.max_rows} rows, {db.timeout_s:g}s time limit). Writes are rejected."
            ),
            input_schema={
                "type": "object",
                "properties": {"sql": {"type": "string", "description": "A single SQLite SELECT statement"}},
                "required": ["sql"],
            },
            run=run_query,
        ),
    ]
