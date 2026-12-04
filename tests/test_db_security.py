import sqlite3

import pytest

from sqlagent.db import QueryError, ReadOnlyDatabase

ATTACKS = [
    "DELETE FROM orders",
    "UPDATE products SET price = 0",
    "INSERT INTO customers VALUES (999, 'x', 'x@x.io', 'x', '2026-01-01')",
    "DROP TABLE orders",
    "CREATE TABLE evil (x)",
    "CREATE TEMP TABLE evil (x)",
    "ATTACH DATABASE 'other.db' AS other",
    "PRAGMA query_only = OFF",
    "PRAGMA writable_schema = ON",
    "SELECT * FROM admin_users",
    "SELECT password_hash FROM admin_users",
    "SELECT o.id FROM orders o JOIN admin_users a ON 1 = 1",
    "SELECT * FROM (SELECT * FROM admin_users)",
    "SELECT name FROM sqlite_master",
    "SELECT sql FROM sqlite_schema",
    "SELECT load_extension('evil')",
    "SELECT 1; DROP TABLE orders",
    "VACUUM",
]


@pytest.mark.parametrize("sql", ATTACKS)
def test_attack_is_rejected(db, sql):
    with pytest.raises(QueryError):
        db.query(sql)


def test_database_is_untouched_after_attacks(db, db_path):
    for sql in ATTACKS:
        with pytest.raises(QueryError):
            db.query(sql)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 400
        assert conn.execute("SELECT COUNT(*) FROM admin_users").fetchone()[0] == 2


def test_select_works_and_reports_truncation(db):
    result = db.query("SELECT * FROM orders")
    assert len(result.rows) == 50 and result.truncated
    assert result.columns == ["id", "customer_id", "order_date", "status"]
    small = db.query("SELECT COUNT(*) AS n FROM orders;")
    assert small.rows == [(400,)] and not small.truncated


def test_runaway_query_is_interrupted(db):
    with pytest.raises(QueryError, match="time limit"):
        db.query("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT COUNT(*) FROM c")


def test_hidden_tables_are_invisible_to_introspection(db):
    names = {name for name, _ in db.tables()}
    assert names == {"customers", "products", "orders", "order_items"}
    with pytest.raises(QueryError, match="Unknown table"):
        db.columns("admin_users")


def test_foreign_keys_are_reported(db):
    cols = {c.name: c for c in db.columns("order_items")}
    assert cols["order_id"].references == "orders.id"
    assert cols["product_id"].references == "products.id"


def test_missing_database_gives_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="sqlagent seed"):
        ReadOnlyDatabase(tmp_path / "missing.db")
