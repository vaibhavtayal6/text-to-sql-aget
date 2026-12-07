"""Checkpoint 1 tests.  Run: pytest -q"""

import sqlite3

import pandas as pd
import pytest

from database import clean_frame, connect, describe, ingest, seed_demo, to_identifier


@pytest.mark.parametrize("raw, expected", [
    ("Txn Date (UTC)", "txn_date_utc"),
    ("Amount ($)", "amount"),
    ("2024 Revenue", "c_2024_revenue"),
    ("Order", "order_"),
    ("   ", "col"),
])
def test_to_identifier(raw, expected):
    assert to_identifier(raw) == expected


def test_clean_frame_handles_messy_financial_columns():
    raw = pd.DataFrame({
        "Txn Date": ["03/14/2025", "03/15/2025", None],
        "Amount ($)": ["$1,204.50", "(300.00)", "-20"],
        "Group": ["a", "b", "c"],
        "Amount": [1, 2, 3],           # collides with 'Amount ($)' after cleaning
    })
    df = clean_frame(raw)
    assert list(df.columns) == ["txn_date", "amount", "group_", "amount_2"]
    assert df["txn_date"].tolist() == ["2025-03-14", "2025-03-15", None]
    assert df["amount"].tolist() == [1204.5, -300.0, -20.0]


def test_demo_warehouse_and_read_only_guarantee(tmp_path):
    db = tmp_path / "w.db"
    counts = seed_demo(db, n_customers=50)
    assert set(counts) == {"customers", "user_activity", "accounts", "transactions", "invoices"}
    assert counts["customers"] == 50

    conn = connect(db)  # read-only by default
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM customers")
    conn.close()


def test_ingest_user_csv(tmp_path):
    csv = tmp_path / "Bank Statement.csv"
    csv.write_text("Date,Description,Amount\n2025-01-03,Coffee,\"$4.50\"\n2025-01-04,Salary,\"$3,000.00\"\n")
    db = tmp_path / "w.db"
    assert ingest([csv], db, fresh=True) == {"bank_statement": 2}
    assert describe(db) == {"bank_statement": 2}
    with connect(db) as conn:
        assert conn.execute("SELECT SUM(amount) FROM bank_statement").fetchone()[0] == 3004.5
