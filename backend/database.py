"""Checkpoint 1 - the data layer.

Everything the agent will ever "see" lives in one SQLite file (the warehouse).
This module has exactly three jobs:

    seed_demo()  build a reproducible demo warehouse (SaaS retention + finance)
    ingest()     load YOUR files (CSV / Excel / Parquet), e.g. a financial dataset
    connect()    open the warehouse - READ-ONLY unless the caller explicitly asks

CLI:
    python database.py demo                    # build the demo warehouse
    python database.py load bank.csv q3.xlsx   # add your own files
    python database.py load --fresh bank.csv   # warehouse with ONLY your files
    python database.py info                    # tables and row counts
"""

from __future__ import annotations

import argparse
import random
import re
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from config import settings

# ---------------------------------------------------------------------------
# 1. Connections
# ---------------------------------------------------------------------------


def connect(db_path: Path = settings.db_path, *, read_only: bool = True) -> sqlite3.Connection:
    """Open the warehouse.

    Read-only is the DEFAULT on purpose: the agent will only ever get a
    read-only handle, so even a perfectly crafted `DROP TABLE` coming out of
    the LLM is rejected by the database engine itself - not by a prompt, not by
    a regex. This is the innermost safety layer; later checkpoints add more.
    """
    db_path = Path(db_path)
    if not read_only:
        return sqlite3.connect(db_path)
    if not db_path.exists():
        # mode=ro never creates a file, but fail with a helpful message.
        raise FileNotFoundError(f"{db_path} not found - run `python database.py demo` first.")
    # `mode=ro` is enforced by SQLite's engine: any write raises OperationalError.
    return sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)


def describe(db_path: Path = settings.db_path) -> dict[str, int]:
    """Return {table: row_count} - a quick sanity check of what got loaded."""
    with closing(connect(db_path)) as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}


# ---------------------------------------------------------------------------
# 2. Ingesting your own data (e.g. a financial dataset)
# ---------------------------------------------------------------------------
# Real-world files are messy: "Txn Date", "Amount ($)", "$1,204.50", "(300.00)",
# "03/14/2025". If we load them raw, the LLM must write `"Amount ($)"` with
# exact quoting and compare dates stored as US-format text - two of the most
# common reasons generated SQL fails. Cleaning at load time removes whole
# classes of errors BEFORE the agent ever runs. Cheap fix upstream > expensive
# self-correction loop downstream.

SUPPORTED_SUFFIXES = {".csv", ".xlsx", ".xls", ".parquet"}

# Words an LLM would have to quote if used as identifiers ("order", "group"...).
_SQL_RESERVED = {
    "all", "and", "as", "asc", "between", "by", "case", "check", "column", "create",
    "default", "delete", "desc", "distinct", "drop", "else", "end", "from", "group",
    "having", "in", "index", "insert", "is", "join", "key", "like", "limit", "not",
    "null", "on", "or", "order", "primary", "references", "select", "set", "table",
    "then", "to", "transaction", "union", "update", "values", "when", "where",
}
_DATE_LIKE = re.compile(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}")          # 2025-03-14, 03/14/2025
_MONEY_LIKE = re.compile(r"^\(?-?\s?[$€£₹]?\s?-?[\d,]+(\.\d+)?\)?$")  # $1,204.50, (300.00)
_MATCH_THRESHOLD = 0.95  # share of non-null values that must match before we convert a column


def to_identifier(name: object) -> str:
    """'Txn Date (UTC)' -> 'txn_date_utc', 'SepalLengthCm' -> 'sepal_length_cm'.
    Safe, unquoted, snake_case SQL name (word boundaries help the LLM and retrieval)."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(name))  # split camelCase, keep 'ID' whole
    ident = re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_").lower() or "col"
    if ident[0].isdigit():
        ident = f"c_{ident}"   # identifiers can't start with a digit unquoted
    if ident in _SQL_RESERVED:
        ident = f"{ident}_"    # 'order' -> 'order_'
    return ident


def _dedupe(names: list[str]) -> list[str]:
    """['amount', 'amount'] -> ['amount', 'amount_2'] (two headers can collide after cleaning)."""
    seen: dict[str, int] = {}
    out = []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n}_{seen[n]}")
    return out


def _to_iso(values: pd.Series) -> pd.Series:
    """Datetimes -> ISO-8601 text.

    SQLite has no DATE type. ISO text ('2025-03-14') sorts correctly and works
    with date()/strftime(), so "last quarter" filters just work. Date-only
    columns stay date-only; real timestamps keep their time part.
    """
    present = values.dropna()
    has_time = bool((present != present.dt.normalize()).any())
    fmt = "%Y-%m-%d %H:%M:%S" if has_time else "%Y-%m-%d"
    return values.dt.strftime(fmt).astype(object).where(values.notna(), None)


def _to_number(values: pd.Series) -> pd.Series:
    """'$1,204.50' -> 1204.5, '(300.00)' -> -300.0 (accounting negative)."""
    text = values.astype("string").str.strip()
    negative = text.str.startswith("(") & text.str.endswith(")")
    number = pd.to_numeric(text.str.replace(r"[^\d.\-]", "", regex=True), errors="coerce")
    return number.where(~negative.fillna(False), -number)


def clean_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Normalise a raw DataFrame so the LLM can query it without tripping up."""
    frame = frame.dropna(how="all").dropna(axis=1, how="all").copy()
    frame.columns = _dedupe([to_identifier(c) for c in frame.columns])

    for col in frame.columns:
        series = frame[col]
        if pd.api.types.is_datetime64_any_dtype(series):
            frame[col] = _to_iso(series)
            continue
        # pandas 3 stores text as dtype 'str', older pandas as 'object': accept both.
        if not (pd.api.types.is_string_dtype(series) or pd.api.types.is_object_dtype(series)):
            continue  # already numeric/bool - leave it alone
        text = series.dropna().astype(str).str.strip()
        if text.empty:
            continue
        # Convert only when the evidence is overwhelming (>=95% of values match);
        # a wrong conversion silently destroys data, a missed one just stays text.
        if text.str.match(_DATE_LIKE).mean() >= _MATCH_THRESHOLD:
            frame[col] = _to_iso(pd.to_datetime(series, errors="coerce", format="mixed"))
        elif text.str.match(_MONEY_LIKE).mean() >= _MATCH_THRESHOLD:
            frame[col] = _to_number(series)
    return frame


def _read(path: Path, max_rows: int | None = None) -> Iterator[tuple[str, pd.DataFrame]]:
    """Yield (table_name, frame). An Excel workbook yields one table per sheet.
    `max_rows` caps each table, so a 5 GB download can't exhaust memory."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        yield to_identifier(path.stem), pd.read_csv(path, nrows=max_rows, low_memory=False)
    elif suffix == ".parquet":
        frame = pd.read_parquet(path)
        yield to_identifier(path.stem), frame if max_rows is None else frame.head(max_rows)
    elif suffix in {".xlsx", ".xls"}:
        sheets = pd.read_excel(path, sheet_name=None, nrows=max_rows)
        for sheet, frame in sheets.items():
            name = path.stem if len(sheets) == 1 else f"{path.stem}_{sheet}"
            yield to_identifier(name), frame
    else:
        raise ValueError(f"Unsupported file {path.name}; expected one of {sorted(SUPPORTED_SUFFIXES)}")


def ingest(paths: Iterable[Path | str], db_path: Path = settings.db_path, *, fresh: bool = False,
           max_rows: int | None = settings.max_table_rows) -> dict[str, int]:
    """Load files into the warehouse. Returns {table: rows_loaded}.

    A table with the same name is replaced. `fresh=True` wipes the warehouse
    first, so the agent sees ONLY your dataset (a smaller schema = less for the
    LLM to get confused by).
    """
    db_path = Path(db_path)
    if fresh:
        db_path.unlink(missing_ok=True)
    loaded: dict[str, int] = {}
    # Writable handle is used ONLY here, at load time - never by the agent.
    with closing(connect(db_path, read_only=False)) as conn:
        for raw in paths:
            for table, frame in _read(Path(raw), max_rows):
                frame = clean_frame(frame)
                frame.to_sql(table, conn, if_exists="replace", index=False)
                loaded[table] = len(frame)
        conn.commit()
    return loaded


# ---------------------------------------------------------------------------
# 3. Demo warehouse
# ---------------------------------------------------------------------------
# Why ship demo data?  So the project runs end-to-end before you own any data,
# and so tests are reproducible.  Why TWO domains (SaaS + finance) and 5 tables?
# Because "schema retrieval" (Checkpoint 3) only matters when there are tables
# the agent should IGNORE. A single-table demo would hide that problem.
#
# The SQL comments below are deliberate (a comment on the CREATE line describes
# the table, a comment after a column describes the column): SQLite stores the CREATE statement
# verbatim (comments included) in sqlite_master. Later we hand that text to the
# LLM, so these comments become documentation the model reads.

DEMO_DDL = """
CREATE TABLE customers (  -- one row per customer; the signup month defines the cohort
    customer_id         INTEGER PRIMARY KEY,
    name                TEXT NOT NULL,
    country             TEXT NOT NULL,
    plan                TEXT NOT NULL,      -- free | pro | enterprise
    acquisition_channel TEXT NOT NULL,      -- organic | referral | paid_ads | partner
    signup_date         TEXT NOT NULL       -- ISO 'YYYY-MM-DD'; signup month = cohort
);
CREATE TABLE user_activity (  -- monthly product usage; basis for retention, churn and engagement
    activity_id   INTEGER PRIMARY KEY,
    customer_id   INTEGER NOT NULL REFERENCES customers(customer_id),
    activity_date TEXT NOT NULL,            -- one row per customer per active month
    sessions      INTEGER NOT NULL
);
CREATE TABLE accounts (  -- bank accounts held by customers
    account_id   INTEGER PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers(customer_id),
    account_type TEXT NOT NULL,             -- checking | savings | credit
    currency     TEXT NOT NULL,
    opened_date  TEXT NOT NULL
);
CREATE TABLE transactions (  -- bank account money movements: spending, income, transfers
    transaction_id   INTEGER PRIMARY KEY,
    account_id       INTEGER NOT NULL REFERENCES accounts(account_id),
    transaction_date TEXT NOT NULL,
    amount           REAL NOT NULL,         -- positive = money in (income), negative = money out (spending)
    category         TEXT NOT NULL,
    merchant         TEXT
);
CREATE TABLE invoices (  -- subscription billing: revenue we invoiced, payments and overdue debt
    invoice_id  INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    issue_date  TEXT NOT NULL,
    due_date    TEXT NOT NULL,
    paid_date   TEXT,                       -- NULL until paid
    amount      REAL NOT NULL,
    status      TEXT NOT NULL               -- paid | open | overdue
);
CREATE INDEX idx_activity_customer ON user_activity(customer_id, activity_date);
CREATE INDEX idx_accounts_customer ON accounts(customer_id);
CREATE INDEX idx_transactions_account ON transactions(account_id, transaction_date);
CREATE INDEX idx_invoices_customer ON invoices(customer_id, issue_date);
"""

_PLAN_PRICE = {"free": 0.0, "pro": 49.0, "enterprise": 499.0}
_CHANNEL_EFFECT = {"organic": 0.0, "referral": 0.08, "paid_ads": -0.07, "partner": 0.03}
_PLAN_EFFECT = {"free": -0.08, "pro": 0.02, "enterprise": 0.08}
_TXN_CATEGORIES = [  # (category, merchants, min, max)  sign of amount = direction
    ("salary", ["Payroll Inc"], 2500, 6000),
    ("rent", ["City Housing"], -2200, -900),
    ("groceries", ["FreshMart", "GreenGrocer", "SuperSave"], -180, -15),
    ("dining", ["Cafe Uno", "Burger Barn", "Sushi Go"], -90, -8),
    ("travel", ["SkyAir", "RailFast", "CityCab"], -900, -12),
    ("utilities", ["PowerCo", "AquaWorks", "NetLink"], -250, -30),
    ("transfer", [None], -1500, 1500),
]


def _month_start(d: date, offset: int = 0) -> date:
    """First day of the month `offset` months away from d."""
    y, m = divmod(d.month - 1 + offset, 12)
    return date(d.year + y, m + 1, 1)


def _random_day(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, max((end - start).days, 0)))


def seed_demo(db_path: Path = settings.db_path, *, n_customers: int = 2_000, seed: int = 42) -> dict[str, int]:
    """Build a fresh demo warehouse covering the last 24 months up to today.

    Dates are anchored on today so "last quarter" always has data.  A fixed
    `seed` makes the generated data identical on every run (for a given day).
    Retention is NOT uniform: it depends on plan, channel and cohort month, so
    questions like "which cohort retained best?" have a real answer.
    """
    rng = random.Random(seed)
    today = date.today()
    first_month = _month_start(today, -24)
    cohort_effect = {i: rng.uniform(-0.06, 0.06) for i in range(25)}

    customers, activity, accounts, transactions, invoices = [], [], [], [], []
    for cid in range(1, n_customers + 1):
        plan = rng.choices(list(_PLAN_PRICE), weights=[55, 35, 10])[0]
        channel = rng.choice(list(_CHANNEL_EFFECT))
        signup = _random_day(rng, first_month, today)
        customers.append((cid, f"Customer {cid:05d}", rng.choice(["US", "UK", "IN", "DE", "BR"]),
                          plan, channel, signup.isoformat()))

        # --- activity: a customer stays active month-to-month until they churn
        cohort_idx = (signup.year - first_month.year) * 12 + signup.month - first_month.month
        p_stay = min(0.97, 0.80 + _CHANNEL_EFFECT[channel] + _PLAN_EFFECT[plan] + cohort_effect[cohort_idx])
        month, offset = _month_start(signup), 0
        while month <= today:
            if offset > 0 and rng.random() > p_stay:
                break  # churned - never comes back
            lo = signup if offset == 0 else month
            day = _random_day(rng, lo, min(_month_start(month, 1) - timedelta(days=1), today))
            activity.append((cid, day.isoformat(), rng.randint(1, 40)))
            if plan != "free":  # paying customers get a monthly invoice
                due = day + timedelta(days=30)
                if due < today - timedelta(days=5) and rng.random() < 0.93:
                    status, paid = "paid", (day + timedelta(days=rng.randint(0, 35))).isoformat()
                else:
                    status, paid = ("overdue" if due < today else "open"), None
                invoices.append((cid, day.isoformat(), due.isoformat(), paid, _PLAN_PRICE[plan], status))
            month, offset = _month_start(month, 1), offset + 1

        # --- finance: 1-2 bank accounts per customer, each with transactions
        for _ in range(rng.randint(1, 2)):
            account_id = len(accounts) + 1
            opened = _random_day(rng, signup, today)
            accounts.append((account_id, cid, rng.choice(["checking", "savings", "credit"]),
                             rng.choice(["USD", "USD", "EUR", "GBP"]), opened.isoformat()))
            for _ in range(rng.randint(5, 40)):
                category, merchants, lo_amt, hi_amt = rng.choice(_TXN_CATEGORIES)
                transactions.append((account_id, _random_day(rng, opened, today).isoformat(),
                                     round(rng.uniform(lo_amt, hi_amt), 2), category, rng.choice(merchants)))

    db_path = Path(db_path)
    db_path.unlink(missing_ok=True)  # always rebuild from scratch -> reproducible
    with closing(connect(db_path, read_only=False)) as conn:
        conn.executescript(DEMO_DDL)
        conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", customers)
        conn.executemany("INSERT INTO user_activity (customer_id, activity_date, sessions) VALUES (?,?,?)", activity)
        conn.executemany("INSERT INTO accounts VALUES (?,?,?,?,?)", accounts)
        conn.executemany("INSERT INTO transactions (account_id, transaction_date, amount, category, merchant) "
                         "VALUES (?,?,?,?,?)", transactions)
        conn.executemany("INSERT INTO invoices (customer_id, issue_date, due_date, paid_date, amount, status) "
                         "VALUES (?,?,?,?,?,?)", invoices)
        conn.commit()
    return describe(db_path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Build / inspect the text-to-SQL warehouse.")
    parser.add_argument("--db", type=Path, default=settings.db_path, help="warehouse file")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="build the demo SaaS + finance warehouse")
    load = sub.add_parser("load", help="load CSV / Excel / Parquet files")
    load.add_argument("files", nargs="+", type=Path)
    load.add_argument("--fresh", action="store_true", help="start an empty warehouse first")
    sub.add_parser("info", help="list tables and row counts")
    args = parser.parse_args()

    if args.command == "demo":
        counts = seed_demo(args.db)
    elif args.command == "load":
        ingest(args.files, args.db, fresh=args.fresh)
        counts = describe(args.db)
    else:
        counts = describe(args.db)

    print(f"Warehouse: {args.db}")
    for table, rows in counts.items():
        print(f"  {table:<20} {rows:>8,} rows")


if __name__ == "__main__":
    main()
