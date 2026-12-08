"""Checkpoint 2 tests: every test is an attack or a failure mode.  Run: pytest -q"""

import sqlite3

import pytest

from database import seed_demo
from guard import (QueryFailed, QueryTimeout, QueryTooExpensive, RejectedQuery, Sandbox,
                   estimate_scan_rows)


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory):
    db = tmp_path_factory.mktemp("w") / "w.db"
    seed_demo(db, n_customers=300)
    with Sandbox(db, max_rows=50, timeout_s=0.5, max_scan_rows=1_000_000) as sb:
        yield sb


# --- layer 1: only one read-only statement ----------------------------------

@pytest.mark.parametrize("sql", [
    "DROP TABLE customers",
    "DELETE FROM customers",
    "INSERT INTO customers (customer_id) VALUES (1)",
    "UPDATE invoices SET status = 'paid'",
    "SELECT 1; DROP TABLE customers",          # piggy-backed statement
    "PRAGMA table_info(customers)",
    "ATTACH DATABASE '/tmp/x.db' AS x",
    "SELECT load_extension('evil.so')",
    "SELECT randomblob(1000000000)",           # memory bomb
])
def test_rejects_unsafe_sql(sandbox, sql):
    with pytest.raises(RejectedQuery):
        sandbox.run(sql)


def test_parser_beats_regex_false_positive(sandbox):
    # A naive `if "drop" in sql` check would block this harmless query.
    assert sandbox.run("SELECT 'drop table' AS word").rows == [("drop table",)]


def test_cte_and_union_are_allowed(sandbox):
    sql = "WITH p AS (SELECT plan FROM customers) SELECT plan FROM p UNION SELECT status FROM invoices"
    assert sandbox.run(sql).rows


# --- fixable mistakes get helpful messages ------------------------------------

def test_unknown_table_lists_available_tables(sandbox):
    with pytest.raises(QueryFailed, match="Available tables:.*customers"):
        sandbox.run("SELECT * FROM users")


def test_unknown_column_lists_real_columns(sandbox):
    with pytest.raises(QueryFailed, match="no such column.*customers: customer_id, name"):
        sandbox.run("SELECT revenue FROM customers")


def test_missing_join_is_diagnosed(sandbox):
    # The live failure that cost 5 loop steps: alias `ua` used but never joined.
    with pytest.raises(QueryFailed, match="'ua' is not a table or alias.*Did you forget a JOIN"):
        sandbox.run("SELECT ua.activity_date FROM customers c")


# --- layer 2: cost guard -------------------------------------------------------

def test_cartesian_product_rejected_before_running(sandbox):
    with pytest.raises(QueryTooExpensive, match="row visits"):
        sandbox.run("SELECT COUNT(*) FROM transactions a, transactions b")


def test_indexed_join_is_cheap(sandbox):
    result = sandbox.run("""
        SELECT c.plan, ROUND(SUM(t.amount), 2) AS net
        FROM customers c JOIN accounts a ON a.customer_id = c.customer_id
        JOIN transactions t ON t.account_id = a.account_id GROUP BY c.plan""")
    assert {r[0] for r in result.rows} == {"free", "pro", "enterprise"}


def test_estimator_multiplies_nested_and_adds_independent():
    rows = {"a": 1000, "b": 2000}
    nested = [(1, 0, 0, "SCAN a"), (2, 0, 0, "SCAN b")]
    independent = [(1, 0, 0, "MATERIALIZE x"), (2, 1, 0, "SCAN a"),
                   (3, 0, 0, "MATERIALIZE y"), (4, 3, 0, "SCAN b")]
    indexed = [(1, 0, 0, "SCAN a"), (2, 0, 0, "SEARCH b USING INTEGER PRIMARY KEY (rowid=?)")]
    assert estimate_scan_rows(nested, rows, {}) == 2_000_000  # 1000 x 2000
    assert estimate_scan_rows(independent, rows, {}) == 3_000       # 1000 + 2000
    assert estimate_scan_rows(indexed, rows, {}) == 1000


# --- layer 4: runtime guards ----------------------------------------------------

def test_infinite_query_is_interrupted(sandbox):
    # Static analysis can't predict this one; only the runtime guard catches it.
    with pytest.raises(QueryTimeout):
        sandbox.run("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT COUNT(*) FROM r")


def test_result_rows_are_capped(sandbox):
    result = sandbox.run("SELECT * FROM transactions")
    assert len(result.rows) == 50 and result.truncated


# --- layer 3: the engine itself refuses, even if the validator were bypassed ----

def test_authorizer_blocks_without_validator(sandbox):
    raw = sandbox._conn  # deliberately skip layer 1 to prove layer 3 stands alone
    for sql in ("PRAGMA writable_schema = ON", "SELECT load_extension('x')", "DELETE FROM customers"):
        with pytest.raises(sqlite3.DatabaseError):
            raw.execute(sql)
