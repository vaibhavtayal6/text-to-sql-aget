"""Checkpoint 2 - the SQL sandbox and cost guards.

The LLM is an UNTRUSTED code generator. Everything it writes passes through
four independent layers before (and while) it touches data:

    sql ─► 1. validate()       AST check: exactly one read-only query, known tables
        ─► 2. estimate_cost()  EXPLAIN QUERY PLAN: reject cartesian/runaway plans up front
        ─► 3. sandbox conn     read-only + authorizer allow-list + size limits   (engine-enforced)
        ─► 4. runtime guard    progress handler kills the query at the deadline;
                               fetchmany() caps rows returned

Why so many layers? Each one is cheap, and each one covers a hole in the
others. Layer 1 gives the LLM clear, fixable error messages. Layer 3 holds
even if the parser is fooled. Layer 4 stops what no static analysis can
predict.

Errors are TYPED, because the agent loop (CP5) reacts differently to each:
    QueryFailed      -> fixable mistake (bad column, syntax): feed back, retry
    QueryTooExpensive / QueryTimeout -> rewrite smaller (filters, LIMIT, join keys)
    RejectedQuery    -> forbidden (write, PRAGMA...): never retry the same thing
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp

from config import settings
from database import connect

# ---------------------------------------------------------------------------
# Errors: every message is written FOR THE LLM, since it's the one that has to fix it.
# ---------------------------------------------------------------------------


class GuardError(Exception):
    """Base class: anything that stops a query from returning results."""


class RejectedQuery(GuardError):
    """The query is not allowed at all (write, multi-statement, forbidden function)."""


class QueryFailed(GuardError):
    """Allowed, but wrong: syntax error, unknown table/column. Fixable by the LLM."""


class QueryTooExpensive(GuardError):
    """The plan predicts too much work. Rewrite with filters / proper join keys."""


class QueryTimeout(GuardError):
    """Exceeded the wall-clock budget and was interrupted inside the engine."""


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool          # True if more rows existed than max_rows
    elapsed_ms: float
    estimated_scan_rows: int


# ---------------------------------------------------------------------------
# Layer 1 - static validation on the parsed AST
# ---------------------------------------------------------------------------
# Why parse instead of regex like `if "DROP" in sql`?  Regex is both too strict
# (rejects `SELECT 'drop' AS word`) and too weak (misses `dRoP`, comments,
# `;` tricks). A parser sees the real structure of the statement.

# Node types that mean "this changes something": none may appear ANYWHERE in the tree.
_FORBIDDEN_NODES = tuple(getattr(exp, name) for name in (
    "Insert", "Update", "Delete", "Merge", "Drop", "Create", "Alter", "TruncateTable",
    "Command", "Pragma", "Attach", "Detach", "Transaction", "Commit", "Rollback",
) if hasattr(exp, name))

# SQLite functions that touch the filesystem, load native code, or allocate
# arbitrary memory. The authorizer (layer 3) blocks them too.
_FORBIDDEN_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit",
                        "fts3_tokenizer", "randomblob", "zeroblob"}


def _function_name(node: exp.Func) -> str:
    return (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()


def validate(sql: str, known_tables: set[str], *, max_chars: int = settings.max_sql_chars) -> exp.Query:
    """Return the parsed query, or raise a GuardError explaining what to fix."""
    if len(sql) > max_chars:
        raise RejectedQuery(f"SQL is {len(sql)} characters; the limit is {max_chars}. Write a shorter query.")
    try:
        statements = [s for s in sqlglot.parse(sql, read="sqlite") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise QueryFailed(f"SQL syntax error: {e}") from None

    if len(statements) != 1:
        # Stops "SELECT 1; DROP TABLE x" - the classic piggy-backed statement.
        raise RejectedQuery(f"Expected exactly one statement, got {len(statements)}. Send a single SELECT.")
    tree = statements[0]
    if not isinstance(tree, exp.Query):  # Select, Union/Intersect/Except, WITH ... SELECT
        raise RejectedQuery(f"Only SELECT queries are allowed (got {tree.key.upper()}).")
    if bad := next(tree.find_all(*_FORBIDDEN_NODES), None):
        raise RejectedQuery(f"Only read-only queries are allowed (found {bad.key.upper()}).")
    for fn in tree.find_all(exp.Func):
        if _function_name(fn) in _FORBIDDEN_FUNCTIONS:
            raise RejectedQuery(f"Function {_function_name(fn)}() is not allowed.")

    # Unknown tables: SQLite would fail too, but we can say what DOES exist,
    # which turns a dead end into a one-step fix for the LLM.
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    used = {t.name.lower() for t in tree.find_all(exp.Table) if t.name}
    known = {t.lower() for t in known_tables}
    if unknown := used - cte_names - known:
        raise QueryFailed(f"Unknown table(s): {', '.join(sorted(unknown))}. "
                          f"Available tables: {', '.join(sorted(known_tables))}.")
    return tree


# ---------------------------------------------------------------------------
# Layer 2 - static cost estimate from the query plan
# ---------------------------------------------------------------------------
# `EXPLAIN QUERY PLAN` returns rows (id, parent, _, detail), e.g.
#     (4, 0, 0, 'SCAN a')               full scan of alias a
#     (6, 0, 0, 'SCAN b')               ...nested inside the scan of a  -> |a| x |b|
#     (8, 0, 0, 'SEARCH c USING INTEGER PRIMARY KEY')  index lookup: ~1 row per outer row
#     (6, 0, 0, 'CORRELATED SCALAR SUBQUERY 1')  runs once PER outer row
# Siblings under the same parent are nested loops, so their scans MULTIPLY.
# Child groups (CTEs, UNION branches, subqueries) run separately, so they ADD.
# This is a rough, pessimistic estimate in "row visits". Its job is only to
# catch disasters (an accidental cartesian product) in ~1ms, before running.

_SCAN = re.compile(r"^(SCAN|SEARCH) (\S+)")


def estimate_scan_rows(plan: list[tuple], table_rows: dict[str, int], aliases: dict[str, str]) -> int:
    children: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for node_id, parent, _, detail in plan:
        children[parent].append((node_id, detail))

    def cost(parent: int) -> int:
        loop, extra, looped = 1, 0, False
        for node_id, detail in children[parent]:
            if m := _SCAN.match(detail):
                kind, name = m.groups()
                looped = True
                if kind == "SCAN":
                    # Unknown names are CTEs/subqueries: their cost is counted in
                    # their own child group, and the runtime guard backs us up.
                    loop *= table_rows.get(aliases.get(name, name).lower(), 1)
                continue  # SEARCH = indexed lookup: doesn't multiply the loop
            sub = cost(node_id)
            extra += loop * sub if detail.startswith("CORRELATED") else sub
        return (loop if looped else 0) + extra

    return cost(0)


# ---------------------------------------------------------------------------
# Layers 3 + 4 - the sandboxed connection
# ---------------------------------------------------------------------------

# The authorizer is called by SQLite for EVERY action while it compiles a
# statement. It's an allow-list: anything not listed here is denied by the engine.
_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ,
                    sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


def _authorizer(action: int, arg1, arg2, _db, _trigger) -> int:
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in _FORBIDDEN_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


class Sandbox:
    """A read-only, guarded query runner. The ONLY way the agent touches data.

    Usage:
        with Sandbox() as sb:
            result = sb.run("SELECT plan, COUNT(*) FROM customers GROUP BY plan")
    """

    def __init__(self, db_path: Path = settings.db_path, *, max_rows: int = settings.max_rows,
                 timeout_s: float = settings.query_timeout_s, max_scan_rows: int = settings.max_scan_rows):
        self.max_rows, self.timeout_s, self.max_scan_rows = max_rows, timeout_s, max_scan_rows
        self._conn = connect(db_path)  # layer 3a: read-only at the engine level (CP1)

        # Row counts feed the cost estimator. Computed once; a production system
        # would use the planner's statistics (sqlite_stat1 / pg_class) instead.
        names = [r[0] for r in self._conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")]
        self.table_rows = {n.lower(): self._conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
        self.tables = set(names)
        # Column names, for error hints. Read now: PRAGMA is blocked once the authorizer is on.
        self.table_columns = {n.lower(): [r[1] for r in self._conn.execute(f'PRAGMA table_info("{n}")')]
                              for n in names}

        # Layer 3b: engine-enforced allow-list (blocks PRAGMA, ATTACH, writes...).
        self._conn.set_authorizer(_authorizer)
        # Layer 3c: hard size limits inside SQLite.
        self._conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)          # no ATTACH of other files
        self._conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 10_000_000)   # no 1 GB strings
        self._conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, settings.max_sql_chars * 2)

    # -- public API ----------------------------------------------------------

    def estimate_cost(self, sql: str, tree: exp.Query) -> int:
        aliases = {t.alias_or_name.lower(): t.name.lower() for t in tree.find_all(exp.Table)}
        plan = self._conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
        return estimate_scan_rows(plan, self.table_rows, aliases)

    def run(self, sql: str) -> QueryResult:
        sql = sql.strip().rstrip(";")
        tree = validate(sql, self.tables)                                    # layer 1
        try:
            estimate = self.estimate_cost(sql, tree)                         # layer 2
        except sqlite3.Error as e:  # e.g. no such column - the planner finds it first
            raise self._translate(e, tree) from None
        if estimate > self.max_scan_rows:
            raise QueryTooExpensive(
                f"Query plan estimates ~{estimate:,} row visits (limit {self.max_scan_rows:,}). "
                "Likely a missing join condition or an unfiltered join of large tables. "
                "Add the proper ON clause, filter earlier, or aggregate before joining.")

        # Layer 4: SQLite calls this every 10k VM instructions; returning
        # non-zero aborts the running statement INSIDE the engine. Unlike a
        # Python-side timeout, this actually frees the database.
        deadline = time.monotonic() + self.timeout_s
        self._conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
        start = time.perf_counter()
        try:
            cursor = self._conn.execute(sql)
            rows = cursor.fetchmany(self.max_rows + 1)  # +1 tells us whether we truncated
        except sqlite3.Error as e:
            raise self._translate(e, tree) from None
        finally:
            self._conn.set_progress_handler(None, 0)

        return QueryResult(
            columns=[d[0] for d in cursor.description],
            rows=rows[: self.max_rows],
            truncated=len(rows) > self.max_rows,
            elapsed_ms=round((time.perf_counter() - start) * 1000, 1),
            estimated_scan_rows=estimate,
        )

    def _translate(self, error: sqlite3.Error, tree: exp.Query) -> GuardError:
        """Map raw SQLite errors to typed, LLM-readable guard errors."""
        msg = str(error)
        if msg.startswith("no such column:"):
            return QueryFailed(f"SQLite error: {msg}. {self._column_hint(msg.split(':', 1)[1].strip(), tree)}")
        if "interrupted" in msg:
            return QueryTimeout(f"Query exceeded {self.timeout_s}s and was stopped. "
                                "Filter to a smaller date range, aggregate earlier, or simplify joins.")
        if "not authorized" in msg:
            return RejectedQuery("The database refused this operation: only plain SELECT queries are allowed.")
        return QueryFailed(f"SQLite error: {msg}")

    def _column_hint(self, missing: str, tree: exp.Query) -> str:
        """Turn 'no such column' into the most likely FIX.

        Raw SQLite says `no such column: ua.activity_date` both when the column
        is misspelled AND when the alias `ua` was never joined. Models misread
        the second case as "the column doesn't exist" and go hunting. Measured
        live: one ambiguous error cost 5 loop steps. A precise hint costs 0.
        """
        aliases = {t.alias_or_name.lower(): t.name.lower() for t in tree.find_all(exp.Table)}
        aliases |= {c.alias_or_name.lower(): "" for c in tree.find_all(exp.CTE)}
        aliases |= {q.alias.lower(): "" for q in tree.find_all(exp.Subquery) if q.alias}
        qualifier, _, column = missing.rpartition(".")
        if qualifier and qualifier.lower() not in aliases:
            return (f"'{qualifier}' is not a table or alias in this query's FROM/JOIN clauses "
                    f"(defined: {', '.join(sorted(aliases)) or 'none'}). Did you forget a JOIN?")
        used = [qualifier.lower()] if qualifier else list(aliases)
        cols = {aliases[a]: self.table_columns[aliases[a]] for a in used if aliases.get(a) in self.table_columns}
        if not cols:
            return "Check the column names in the schema."
        listing = "; ".join(f"{t}: {', '.join(c)}" for t, c in cols.items())
        return f"Column '{column}' does not exist. Available columns -> {listing}."

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Sandbox:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()
