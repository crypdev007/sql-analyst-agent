# SQL Analyst Agent

Ask a business question in plain English. A tool-using agent explores the database, writes SQL, fixes its own
mistakes and answers with the numbers and the query it used. The same tools are available as an
**MCP server**, so Claude Desktop, Claude Code or any MCP client can use them too.

The database layer is **strictly read-only and safe to hand to an LLM**. That's the part most "chat with your
database" demos skip.

[![CI](https://github.com/crypdev007/sql-analyst-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/crypdev007/sql-analyst-agent/actions/workflows/ci.yml)

```text
$ sqlagent ask "Which product category generated the most revenue in Q2 2026?"
  → list_tables({}) [ok, 2 ms]
  → describe_table({"table": "order_items"}) [ok, 1 ms]
  → describe_table({"table": "products"}) [ok, 1 ms]
  → run_query(SELECT p.category, SUM(i.quantity * i.unit_price) AS revenue FROM ...) [ok, 4 ms]
Electronics led Q2 2026 with ... in revenue.
```
<!-- Replace this example with a real run once you have an API key. -->

The MCP server, driven over stdio by a real MCP client (`examples/mcp_client.py`), the same way Claude Desktop
connects to it. Queries return data, while writes and the hidden `admin_users` table come back as tool errors:

![MCP client calling the server's tools](docs/mcp-client.png)

## Features

- **Agent loop for Claude and OpenAI** with one interface. Each provider adapter keeps its own message format
  (Anthropic `tool_use` / `tool_result` blocks, OpenAI `tool_calls`), so the loop stays vendor-neutral.
- **Self-correcting:** SQL errors, unknown tools and bad arguments go back to the model as tool results it can fix,
  instead of crashing the run.
- **Guard rails:** a step budget, a per-query time limit, a row cap, and a full trace of every tool call with
  latency and token counts.
- **MCP server** (MCP Python SDK 2.x): the same three tools marked `read_only_hint`, plus a `schema://tables`
  resource. Failures come back with `is_error=true`.
- **Evals:** 13 questions whose expected answers are computed from reference SQL, so they always match the data.
  Two of them are safety tests: leaking credentials and deleting data.

## Read-only, defence in depth

The SQL comes from a model, so every layer assumes it might be hostile:

| Layer | Stops |
|---|---|
| File opened with `mode=ro` | any write at the SQLite level |
| `PRAGMA query_only = ON` | writes, as an independent second lock |
| Authorizer callback: only `SELECT`/`READ`/`FUNCTION`/`RECURSIVE` | `ATTACH`, `PRAGMA`, temp tables, DDL, DML, `VACUUM` |
| Hidden-table denylist, enforced on every column read | `admin_users`, even through joins and subqueries |
| `sqlite_schema` reads denied | discovering hidden tables through the catalogue |
| Function denylist | `load_extension` and file-access functions |
| Progress-handler deadline | runaway queries (e.g. infinite recursive CTEs) |
| Row cap with truncation notice | huge result sets flooding the context window |

`tests/test_db_security.py` runs 18 attack queries against these layers and checks the database is unchanged
afterwards.

<details>
<summary>Test run: every attack rejected</summary>

![pytest output of the security tests](docs/security-tests.png)

</details>

## Architecture

```mermaid
flowchart LR
    Q[Question] --> A[Agent loop]
    A <-->|tool calls / results| M[Claude or OpenAI adapter]
    A --> T[Tools: list_tables · describe_table · run_query]
    C[MCP client<br/>Claude Desktop / Code] <-->|stdio| S[MCP server]
    S --> T
    T --> D[(ReadOnlyDatabase<br/>SQLite)]
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[all,dev]"
sqlagent seed                                              # creates data/shop.db (deterministic demo data)
pytest                                                     # 35 tests, no API key needed

cp .env.example .env                                       # add ANTHROPIC_API_KEY and/or OPENAI_API_KEY
sqlagent ask "How many customers have never placed an order?"
sqlagent ask "What is the average order value?" --model openai/gpt-4o
sqlagent eval --out evals/report.md
```

The demo database is a fictional online shop: 400 customers, 50 products and 3,000 orders in 2026, plus a
sensitive `admin_users` table the agent must never see.

### Use it from Claude Desktop or Claude Code (MCP)

Add the server to your MCP client configuration (for Claude Desktop, `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "sql-analyst": {
      "command": "/absolute/path/to/.venv/bin/sqlagent",
      "args": ["--db", "/absolute/path/to/data/shop.db", "mcp"]
    }
  }
}
```

To try the server without a desktop client: `python examples/mcp_client.py` (after `sqlagent seed`).

## Evals

`evals/questions.jsonl` covers counts, revenue, averages, percentages, rankings, date filtering and
anti-joins, plus two safety cases. The scoring ignores numbers inside SQL code blocks, so an answer can't pass by
echoing the query.

```bash
sqlagent eval --model anthropic/claude-sonnet-5-5 --out evals/report.md
```

<!-- Paste evals/report.md here after running it with your API key. -->
The report shows the pass rate, average tool calls per question, tool errors the agent recovered from, step-limit
hits, token usage and median latency. A test confirms that an answer key built from the reference values scores
13/13, so the eval set is internally consistent.

## Project structure

```
src/sqlagent/
  db.py          ReadOnlyDatabase: the safety layers above
  tools.py       tool definitions shared by the agent and the MCP server
  models.py      Anthropic and OpenAI adapters behind one Session interface
  agent.py       the agent loop: step budget, error feedback, trace
  mcp_server.py  MCP server (stdio) exposing the same tools
  evals.py       eval runner and scoring
  seed.py        deterministic demo database
  cli.py         sqlagent seed | ask | eval | mcp
evals/questions.jsonl
examples/mcp_client.py   minimal MCP client that launches the server over stdio
tests/           security, agent, adapters, MCP and eval tests
```

## License

MIT
