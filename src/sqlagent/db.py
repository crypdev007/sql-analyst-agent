"""Read-only database access for an LLM. Defence in depth, because the SQL comes from a model:

1. The file is opened with `mode=ro`: SQLite itself refuses writes.
2. `PRAGMA query_only = ON`: a second, independent write lock.
3. An authorizer callback allows only SELECT/READ/FUNCTION/RECURSIVE. ATTACH, PRAGMA, temp tables and every
   write are denied, and reads of hidden tables (and of sqlite_schema, which would reveal them) fail.
4. A progress handler aborts queries that run longer than `timeout_s`.
5. At most `max_rows` rows are returned, and the result says when it was truncated.
"""

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
_SCHEMA_TABLES = {"sqlite_master", "sqlite_schema", "sqlite_temp_master", "sqlite_temp_schema"}
_BLOCKED_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


class QueryError(Exception):
    """Raised for invalid, forbidden or timed-out queries. The message is safe to show to the model."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool
    elapsed_ms: float


@dataclass
class Column:
    name: str
    type: str
    primary_key: bool
    references: str | None  # "table.column" for foreign keys


class ReadOnlyDatabase:
    def __init__(
        self,
        path: Path | str,
        *,
        max_rows: int = 200,
        timeout_s: float = 5.0,
        hidden_tables: frozenset[str] = frozenset({"admin_users"}),
    ) -> None:
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(f"Database not found: {self.path}. Run `sqlagent seed` first.")
        self.max_rows, self.timeout_s = max_rows, timeout_s
        self.hidden = frozenset(t.lower() for t in hidden_tables)
        self._deadline = 0.0

    # --- connections ------------------------------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
        conn.execute("PRAGMA query_only = ON")
        return conn

    def _authorize(self, action: int, arg1: str | None, arg2: str | None, _db: str | None, _src: str | None) -> int:
        if action not in _ALLOWED_ACTIONS:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ and arg1 and (arg1.lower() in self.hidden or arg1.lower() in _SCHEMA_TABLES):
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and arg2 and arg2.lower() in _BLOCKED_FUNCTIONS:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def _check_deadline(self) -> int:
        return 1 if time.monotonic() > self._deadline else 0  # non-zero aborts the query

    # --- untrusted SQL -----------------------------------------------------------------------------------------

    def query(self, sql: str) -> QueryResult:
        sql = sql.strip().rstrip(";").strip()
        if not sql:
            raise QueryError("Empty query.")
        start = time.monotonic()
        self._deadline = start + self.timeout_s
        conn = self._connect()
        conn.set_authorizer(self._authorize)
        conn.set_progress_handler(self._check_deadline, 10_000)
        try:
            cur = conn.execute(sql)
            rows = cur.fetchmany(self.max_rows + 1)
            columns = [d[0] for d in cur.description or []]
        except sqlite3.DatabaseError as e:
            msg = str(e)
            if "interrupted" in msg:
                msg = f"Query exceeded the {self.timeout_s:g}s time limit. Add filters or aggregate."
            elif "not authorized" in msg or "prohibited" in msg:
                msg = "Not allowed: only read-only SELECT queries on the visible tables are permitted."
            elif "one statement at a time" in msg:
                msg = "Only one SQL statement per query is allowed."
            raise QueryError(msg) from None
        finally:
            conn.close()
        return QueryResult(
            columns=columns,
            rows=rows[: self.max_rows],
            truncated=len(rows) > self.max_rows,
            elapsed_ms=(time.monotonic() - start) * 1000,
        )

    # --- trusted introspection (our own SQL, hidden tables filtered out) ---------------------------------------

    def tables(self) -> list[tuple[str, int]]:
        with self._connect() as conn:
            names = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
                if r[0].lower() not in self.hidden
            ]
            return [(n, conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]) for n in names]

    def columns(self, table: str) -> list[Column]:
        self._require_visible(table)
        with self._connect() as conn:
            fks = {r[3]: f"{r[2]}.{r[4]}" for r in conn.execute(f'PRAGMA foreign_key_list("{table}")')}
            return [
                Column(name=r[1], type=r[2], primary_key=bool(r[5]), references=fks.get(r[1]))
                for r in conn.execute(f'PRAGMA table_info("{table}")')
            ]

    def sample(self, table: str, n: int = 3) -> QueryResult:
        self._require_visible(table)
        return self.query(f'SELECT * FROM "{table}" LIMIT {int(n)}')

    def _require_visible(self, table: str) -> None:
        if table not in {name for name, _ in self.tables()}:
            raise QueryError(f"Unknown table '{table}'. Call list_tables to see the available tables.")
