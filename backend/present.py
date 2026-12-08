"""Presentation helpers used by the API: result table, automatic chart choice,
suggested questions and the chat export. Plain functions, so they are unit-tested;
the React frontend only draws what these decide.

Why deterministic rules and not "ask the LLM which chart"?  The data shape already
tells us: a time column + a number is a trend (line), a few categories + a number
is a comparison (bar). Rules are instant, free, and never hallucinate a column.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pandas as pd

from agent import AgentResult, StopReason
from schema import SchemaIndex

_DATE = re.compile(r"^\d{4}-\d{2}(-\d{2})?([ T].*)?$")
MAX_BAR_CATEGORIES = 30
_ADDITIVE = re.compile(r"amount|revenue|sales|price|cost|spend|total|paid|profit|income|quantity|count", re.I)


def to_frame(r: AgentResult) -> pd.DataFrame:
    """The query result as a DataFrame: unique column names, one type per column."""
    seen: dict[str, int] = {}
    cols = []
    for c in r.result.columns:  # SELECT a.amount, b.amount repeats a name
        seen[c] = seen.get(c, 0) + 1
        cols.append(c if seen[c] == 1 else f"{c}_{seen[c]}")
    frame = pd.DataFrame([list(row) for row in r.result.rows], columns=cols)
    for c in frame.columns:  # SQLite allows mixed types per column; the table widget doesn't
        if frame[c].dtype == object and frame[c].map(type).nunique() > 1:
            frame[c] = frame[c].astype(str)
    return frame


@dataclass(frozen=True)
class ChartSpec:
    kind: str          # "line" | "bar"
    x: str
    y: list[str]


def pick_chart(frame: pd.DataFrame) -> ChartSpec | None:
    """Pick a chart from the shape of the result, or None when a table says it better."""
    if len(frame) < 2:
        return None  # a single number is an answer, not a chart
    numeric = [c for c in frame.columns if pd.api.types.is_numeric_dtype(frame[c])
               and not pd.api.types.is_bool_dtype(frame[c])]
    labels = [c for c in frame.columns if c not in numeric]
    if not labels:
        return None
    x = labels[0]
    # Identifier-like numbers (customer_id) are not measures. ONE measure per chart:
    # revenue (~40,000) and invoice count (~200) on one axis would flatten the count.
    y = [c for c in numeric if not c.lower().endswith("id")][:1]
    if not y:
        return None
    values = frame[x].dropna().astype(str)
    if len(values) and values.map(lambda v: bool(_DATE.match(v))).all():
        return ChartSpec("line", x, y)
    if frame[x].nunique() == len(frame) and len(frame) <= MAX_BAR_CATEGORIES:
        return ChartSpec("bar", x, y)
    return None


def chart_frame(frame: pd.DataFrame, spec: ChartSpec) -> pd.DataFrame:
    data = frame[[spec.x, *spec.y]].copy()
    if spec.kind == "line":
        # ISO text sorts chronologically, and keeps exact labels ('2026-06', not 'Jun 07').
        data[spec.x] = data[spec.x].astype(str)
        data = data.sort_values(spec.x)
    return data.set_index(spec.x)


def suggest_questions(index: SchemaIndex, limit: int = 4) -> list[str]:
    """Starter questions built from the profiled schema, so a new user never stares at an
    empty box. No LLM call: it uses what introspection already found (categories, dates, numbers)."""
    out: list[str] = []
    for table in sorted(index.tables.values(), key=lambda t: -t.row_count):
        name = table.name.replace("_", " ")
        numbers = [c for c in table.columns if c.type.upper() in ("REAL", "INTEGER", "NUMERIC", "FLOAT")
                   and not c.primary_key and not c.unique and not c.name.lower().endswith("id")]
        categories = [c for c in table.columns if c.values and 1 < len(c.values) <= 12]
        dates = [c for c in table.columns if c.value_range and _DATE.match(str(c.value_range[0]))]
        if numbers and categories:
            measure = numbers[0].name.replace("_", " ")
            verb = "Total" if _ADDITIVE.search(measure) else "Average"  # sum money, average measurements
            out.append(f"{verb} {measure} by {categories[0].name.replace('_', ' ')} in {name}")
        if numbers and dates:
            out.append(f"How did {numbers[0].name.replace('_', ' ')} change per month in {name}?")
        if categories:
            out.append(f"Which {categories[0].name.replace('_', ' ')} is most common in {name}?")
        if len(out) >= limit:
            break
    return list(dict.fromkeys(out))[:limit] or ["How many rows does each table have?"]


def chat_markdown(title: str, dataset: str, messages: list[dict]) -> str:
    """The whole conversation as a Markdown report: question, answer, SQL, top rows."""
    lines = [f"# {title}", "", f"_Dataset: {dataset}_", ""]
    for m in messages:
        if m["role"] == "user":
            lines += [f"## Q: {m['content']}", ""]
            continue
        r: AgentResult = m["result"]
        lines += [r.answer, ""]
        if r.stop_reason is not StopReason.ANSWERED:
            lines += [f"> Stopped: `{r.stop_reason.value}`", ""]
        if r.sql:
            lines += ["```sql", r.sql.strip(), "```", ""]
        if r.result is not None and r.result.rows:
            lines += [_markdown_table(to_frame(r).head(20)), ""]
    return "\n".join(lines)


def _markdown_table(frame: pd.DataFrame) -> str:
    cell = lambda v: str(v).replace("|", "\\|")  # noqa: E731
    rows = [" | ".join(map(cell, frame.columns)), " | ".join("---" for _ in frame.columns)]
    rows += [" | ".join(map(cell, row)) for row in frame.itertuples(index=False)]
    return "\n".join(f"| {r} |" for r in rows)


# ---------------------------------------------------------------------------
# Activity timeline support: the React timeline shows which tables each query read.
# ---------------------------------------------------------------------------

def sql_tables(sql: str) -> list[str]:
    """Tables a query reads (CTE names excluded), for the chips on a timeline row."""
    import sqlglot
    from sqlglot import exp

    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
    except sqlglot.errors.ParseError:
        return []
    ctes = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    return list(dict.fromkeys(t.name for t in tree.find_all(exp.Table) if t.name not in ctes))
