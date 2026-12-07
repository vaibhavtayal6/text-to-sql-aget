"""Checkpoint 4 - the tools the LLM can call.

What is "tool calling"?
    The LLM cannot run code. Instead we DESCRIBE functions to it (name,
    description, JSON-schema of arguments). When it decides one would help, it
    replies with a structured request, e.g.
        {"name": "run_sql", "args": {"sql": "SELECT ..."}}
    OUR code runs the function and sends the result back. The model only ever
    proposes; the program executes, and every execution goes through our guards.

Design rules used here:
    * Few, sharp tools. Three is enough: discover (list_tables), inspect
      (describe_table), act (run_sql). More tools = more ways to pick wrong.
    * Descriptions are prompts. The model chooses tools by reading them, so they
      say WHEN to use the tool, not just what it does.
    * Tools never raise. Errors come back as data ({"error": ...}) because an
      error is an OBSERVATION the model can learn from (self-correction, CP5).
    * Vendor-neutral. Plain JSON schema + Python; llm.py adapts them to Gemini,
      so swapping providers never touches this file.
"""

from __future__ import annotations

import datetime as dt
import decimal
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

from config import settings
from guard import GuardError, QueryResult, Sandbox
from schema import SchemaIndex

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "list_tables",
        "description": ("List every table in the database with its row count and description. "
                        "Use it when the provided schema seems to be missing a table you need."),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "describe_table",
        "description": ("Show columns, types, example values, value ranges and join keys for tables. "
                        "Use it before querying a table whose schema you have not seen. Never guess column names."),
        "parameters": {
            "type": "object",
            "properties": {"table_names": {"type": "array", "items": {"type": "string"},
                                           "description": "Exact table names, e.g. [\"customers\"]"}},
            "required": ["table_names"],
        },
    },
    {
        "name": "run_sql",
        "description": ("Execute ONE read-only SQLite SELECT query (CTEs allowed) and return the result. "
                        "If it returns an error, read the message, fix the query and call again. "
                        "Aggregate in SQL instead of fetching raw rows."),
        "parameters": {
            "type": "object",
            "properties": {"sql": {"type": "string", "description": "A single SQLite SELECT statement."}},
            "required": ["sql"],
        },
    },
]


@dataclass
class ToolOutcome:
    """What happened when a tool ran: the payload for the LLM plus facts for the agent loop."""
    name: str
    args: dict[str, Any]
    payload: dict[str, Any]                  # JSON sent back to the LLM
    ok: bool
    error_type: str | None = None            # GuardError subclass name, e.g. "QueryFailed"
    result: QueryResult | None = field(default=None, repr=False)  # full result (for the UI)


def _jsonable(value: Any) -> Any:
    """SQLite can return bytes/Decimal/dates; JSON (and the LLM API) can't take those."""
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return value


def lint_values(sql: str, index: SchemaIndex) -> list[str]:
    """Catch the most dangerous failure in text-to-SQL: a filter on a value that
    doesn't exist (`status = 'Paid'` when the data says 'paid'). The query
    SUCCEEDS, returns 0 rows or wrong totals, and nothing raises an error.

    We know every low-cardinality column's real values (CP3 profiling), so we
    check each `column = 'literal'` / `column IN (...)` against them.
    """
    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
    except sqlglot.errors.ParseError:
        return []
    aliases = {t.alias_or_name.lower(): t.name for t in tree.find_all(exp.Table)}
    warnings = []
    for node in tree.find_all(exp.EQ, exp.NEQ, exp.In):
        column = node.this if isinstance(node.this, exp.Column) else node.expression
        if not isinstance(column, exp.Column):
            continue
        literals = node.expressions if isinstance(node, exp.In) else [node.expression, node.this]
        strings = [lit.this for lit in literals if isinstance(lit, exp.Literal) and lit.is_string]
        owners = [aliases[column.table.lower()]] if column.table and column.table.lower() in aliases else aliases.values()
        for owner in owners:
            table = index.tables.get(owner)
            col = next((c for c in table.columns if c.name == column.name), None) if table else None
            if col is None or not col.values:
                continue
            for value in strings:
                if value not in col.values:
                    warnings.append(f"{owner}.{col.name} has no value {value!r}. "
                                    f"Known values: {', '.join(map(repr, col.values))}.")
    return warnings


class Toolbox:
    """Binds the tools to one database. One instance per question (cheap):
    SQLite connections must stay on the thread that created them."""

    def __init__(self, db_path: Path, index: SchemaIndex, *, preview_rows: int = settings.tool_preview_rows):
        self.sandbox = Sandbox(db_path)
        self.index = index
        self.preview_rows = preview_rows
        self._handlers = {"list_tables": self.list_tables, "describe_table": self.describe_table,
                          "run_sql": self.run_sql}

    # -- the three tools -----------------------------------------------------

    def list_tables(self) -> dict:
        return {"tables": [{"name": t.name, "rows": t.row_count, "description": t.comment}
                           for t in self.index.tables.values()]}

    def describe_table(self, table_names: list[str]) -> dict:
        found = [self.index.tables[n] for n in table_names if n in self.index.tables]
        missing = [n for n in table_names if n not in self.index.tables]
        out: dict[str, Any] = {"schema": self.index.render(found)} if found else {}
        if missing:
            out["error"] = f"Unknown table(s): {', '.join(missing)}. Available: {', '.join(self.index.tables)}"
        return out

    def run_sql(self, sql: str) -> QueryResult:
        return self.sandbox.run(sql)  # raises GuardError; converted in call()

    # -- dispatcher ----------------------------------------------------------

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        """Run a tool requested by the LLM. Never raises: everything becomes an outcome."""
        handler = self._handlers.get(name)
        if handler is None:  # models occasionally invent tools
            return ToolOutcome(name, args, {"error": f"Unknown tool '{name}'. Use: {', '.join(self._handlers)}"},
                               ok=False, error_type="UnknownTool")
        try:
            value = handler(**args)
        except GuardError as e:  # typed guard errors -> data the model can act on
            return ToolOutcome(name, args, {"error": type(e).__name__, "message": str(e)},
                               ok=False, error_type=type(e).__name__)
        except TypeError as e:   # wrong/missing arguments from the model
            return ToolOutcome(name, args, {"error": f"Bad arguments for {name}: {e}"},
                               ok=False, error_type="BadArguments")

        if isinstance(value, QueryResult):
            preview = [[_jsonable(v) for v in row] for row in value.rows[: self.preview_rows]]
            payload = {"columns": value.columns, "rows": preview, "row_count": len(value.rows),
                       "truncated": value.truncated or len(value.rows) > self.preview_rows}
            if not value.rows:
                payload["note"] = "Query returned 0 rows - check filters, date ranges and exact value spelling."
            if warnings := lint_values(args["sql"], self.index):
                # A warning, not an error: the query ran. The model decides whether to fix it.
                payload["warnings"] = warnings
            return ToolOutcome(name, args, payload, ok=True, result=value)
        return ToolOutcome(name, args, value, ok="error" not in value,
                           error_type="UnknownTable" if "error" in value else None)

    def close(self) -> None:
        self.sandbox.close()
