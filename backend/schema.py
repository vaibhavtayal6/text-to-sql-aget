"""Checkpoint 3 - schema-aware retrieval.

Problem: a real warehouse (or your financial export) can have dozens of tables
and hundreds of columns. Dumping all of it into the prompt makes the LLM:
    * slower and more expensive (every token is paid for, on every loop step),
    * WORSE: irrelevant tables are distractors, e.g. it joins the wrong `amount`.

So for each question we hand the LLM only what it needs:

    question ─► rank tables (lexical BM25  +  optional Gemini embeddings, fused with RRF)
             ─► keep top-k  ─► add "bridge" tables needed to JOIN them
             ─► render a compact schema card: columns, comments, real values, ranges, join keys

Retrieval is a HINT, not a gate: in CP4 the agent also gets tools to list and
describe any table, so a retrieval miss costs one extra step instead of a wrong answer.

CLI:  python schema.py "which cohort had the best retention last quarter?"
"""

from __future__ import annotations

import argparse
import math
import re
import sqlite3
from collections import Counter, deque
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from config import settings
from database import connect

# (texts, task_type) -> one vector per text. Injected, so tests and offline runs need no API.
Embedder = Callable[[list[str], str], list[list[float]]]

_STATS_SAMPLE = 50_000    # profile at most this many rows per column (bounded cost on big tables)
_MAX_CATEGORIES = 20      # <= this many distinct values -> list them all (status, category...)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_NUMERIC_TYPES = ("INT", "REAL", "FLOA", "DOUB", "NUM", "DEC")


# ---------------------------------------------------------------------------
# 1. Introspection: turn the database into rich, structured metadata
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    primary_key: bool = False
    unique: bool = False                # every value distinct (a key you can safely join TO)
    comment: str = ""
    values: tuple[str, ...] = ()        # ALL distinct values, for low-cardinality text
    examples: tuple[str, ...] = ()      # a few examples, for high-cardinality text
    value_range: tuple | None = None    # (min, max) for numbers and dates


@dataclass(frozen=True)
class Table:
    name: str
    row_count: int
    columns: tuple[Column, ...]
    comment: str = ""
    # (column, other_table, other_column); inferred=True when guessed from names, not declared
    joins: tuple[tuple[str, str, str, bool], ...] = field(default=())

    def document(self) -> str:
        """The text that represents this table for SEARCH (not shown to the LLM).

        Includes names, comments and actual values: a question about "groceries"
        should find `transactions` because 'groceries' is a value in `category`.
        The table name is repeated as a cheap way to weight it more.
        """
        parts = [self.name, self.name, self.comment]
        for c in self.columns:
            parts += [c.name, c.comment, *c.values]
        return " ".join(parts)

    def render(self) -> str:
        """Compact schema card for the PROMPT.  Why not raw DDL?  DDL lacks the
        two things LLMs get wrong most: the exact spelling of values
        ('paid' vs 'Paid') and the data's date range ("last quarter" of WHAT?)."""
        header = f"TABLE {self.name} ({self.row_count:,} rows)"
        lines = [f"{header}  -- {self.comment}" if self.comment else header]
        for c in self.columns:
            line = f"  {c.name} {c.type}{' PRIMARY KEY' if c.primary_key else ''}"
            notes = [c.comment] if c.comment else []
            if c.values and not all(v in c.comment for v in c.values):  # skip if comment already lists them
                notes.append("values: " + ", ".join(repr(v) for v in c.values))
            elif c.examples:
                notes.append("e.g. " + ", ".join(repr(v) for v in c.examples))
            if c.value_range:
                notes.append(f"range {c.value_range[0]} .. {c.value_range[1]}")
            lines.append(line + ("  -- " + " | ".join(notes) if notes else ""))
        return "\n".join(lines)


def _ddl_comments(ddl: str) -> tuple[str, dict[str, str]]:
    """Pull `-- comments` out of a CREATE TABLE statement.
    Comment on the CREATE line -> table comment; after a column -> column comment."""
    table_comment, column_comments = "", {}
    for i, line in enumerate((ddl or "").splitlines()):
        if "--" not in line:
            continue
        code, comment = line.split("--", 1)
        if i == 0:
            table_comment = comment.strip()
        elif m := re.match(r'\s*"?(\w+)"?\s', code):
            column_comments[m.group(1)] = comment.strip()
    return table_comment, column_comments


def _profile_column(conn: sqlite3.Connection, table: str, name: str, col_type: str) -> dict:
    """Look at the actual data: categories, examples and ranges."""
    if name.lower() == "id" or name.lower().endswith("_id"):
        # Keys: ranges/examples are noise, but uniqueness decides whether a join is safe.
        unique = conn.execute(f'SELECT COUNT("{name}") = COUNT(DISTINCT "{name}") FROM "{table}"').fetchone()[0]
        return {"unique": bool(unique)}
    sample = f'(SELECT "{name}" AS v FROM "{table}" WHERE "{name}" IS NOT NULL LIMIT {_STATS_SAMPLE})'
    if any(t in col_type.upper() for t in _NUMERIC_TYPES):
        lo, hi = conn.execute(f"SELECT MIN(v), MAX(v) FROM {sample}").fetchone()
        return {"value_range": (lo, hi)} if lo is not None else {}

    top = [r[0] for r in conn.execute(
        f"SELECT v FROM {sample} GROUP BY v ORDER BY COUNT(*) DESC LIMIT {_MAX_CATEGORIES + 1}")]
    if not top:
        return {}
    if _ISO_DATE.match(str(top[0])):  # ISO text dates (guaranteed by CP1's cleaning)
        lo, hi = conn.execute(f"SELECT MIN(v), MAX(v) FROM {sample}").fetchone()
        return {"value_range": (lo, hi)}
    if len(top) <= _MAX_CATEGORIES:
        return {"values": tuple(map(str, top))}
    return {"examples": tuple(str(v)[:40] for v in top[:3])}


def _infer_joins(tables: dict[str, Table]) -> list[tuple[str, str, str]]:
    """CSV/Excel files have no declared foreign keys, so guess them: a `*_id`
    column shared by two tables is a join key, but ONLY if it is unique on at
    least one side. Joining two many-rows-per-key tables (invoices x activity
    on customer_id) "fans out": every row pairs with every row, silently
    inflating SUMs. A wrong join hint is worse than none."""
    holders: dict[str, list[tuple[Table, Column]]] = {}
    for t in tables.values():
        for c in t.columns:
            if c.name.lower().endswith("_id"):
                holders.setdefault(c.name, []).append((t, c))
    pairs = []
    for col, owners in holders.items():
        for ta, ca in owners:
            for tb, cb in owners:
                if ta is not tb and (ca.unique or ca.primary_key or cb.unique or cb.primary_key):
                    pairs.append((ta.name, tb.name, col))
    return pairs


def introspect(db_path: Path = settings.db_path) -> list[Table]:
    """Read every table's columns, comments, foreign keys and value profile.

    Uses a plain read-only connection (not the Sandbox): this is OUR trusted
    code, and it needs PRAGMA, which the sandbox deliberately forbids.
    """
    with closing(connect(db_path)) as conn:
        rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' "
                            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        tables: dict[str, Table] = {}
        for name, ddl in rows:
            table_comment, col_comments = _ddl_comments(ddl)
            columns = tuple(
                Column(cname, ctype or "TEXT", primary_key=bool(pk), comment=col_comments.get(cname, ""),
                       **_profile_column(conn, name, cname, ctype or ""))
                for _, cname, ctype, _notnull, _default, pk in conn.execute(f'PRAGMA table_info("{name}")'))
            joins = tuple((fk[3], fk[2], fk[4] or fk[3], False)          # (from, table, to)
                          for fk in conn.execute(f'PRAGMA foreign_key_list("{name}")'))
            count = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            tables[name] = Table(name, count, columns, table_comment, joins)

    # Declared joins must be visible from BOTH sides (customers <-> accounts) ...
    edges: dict[str, list] = {n: list(t.joins) for n, t in tables.items()}
    for n, t in tables.items():
        for col, other, other_col, _ in t.joins:
            if other in edges and other != n:
                edges[other].append((other_col, n, col, False))
    # ... and inferred joins only fill gaps where nothing was declared.
    for a, b, col in _infer_joins(tables):
        if not any(j[1] == b for j in edges[a]):
            edges[a].append((col, b, col, True))
    return [Table(t.name, t.row_count, t.columns, t.comment, tuple(edges[n])) for n, t in tables.items()]


# ---------------------------------------------------------------------------
# 2. Ranking: lexical (BM25) + semantic (embeddings), fused with RRF
# ---------------------------------------------------------------------------
# Why BM25?  Free, instant, deterministic, no API, and strong on exact terms
#   (column names, category values). Weak on synonyms ("churn" vs "activity").
# Why embeddings?  They capture meaning ("stickiness" ~ "retention"), but cost
#   an API call and are fuzzy on exact identifiers.
# Why RRF (reciprocal rank fusion) to combine them?  The two scores live on
#   different scales (BM25 ~0..15, cosine ~0..1); RRF only uses RANKS:
#   score = sum 1/(60 + rank). No tuning, robust, the standard hybrid-search trick.

_STOPWORDS = set("""a an and are as at be best by did do does each for from had has have how i in is it
last me most my of on or our per show than that the their this to top us was we were what when which
who with worst give list many much""".split())


def tokenize(text: str) -> list[str]:
    """'Monthly Revenues by plan_type' -> ['monthly', 'revenue', 'plan', 'type']"""
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):  # also splits snake_case on "_"
        if w in _STOPWORDS or len(w) < 2:
            continue
        if w.endswith("ies") and len(w) > 4:
            w = w[:-3] + "y"                 # categories -> category
        elif w.endswith("ing") and len(w) > 6:
            w = w[:-3]                       # spending -> spend
        elif w.endswith("s") and not w.endswith(("ss", "us", "is")) and len(w) > 3:
            w = w[:-1]                       # invoices -> invoice
        out.append(w)
    return out


class BM25:
    """Okapi BM25: the classic search-engine ranking function, in 15 lines.

    A term scores higher when it is RARE across tables (idf) and FREQUENT in
    this table, with diminishing returns (k1) and normalized for doc length (b).
    """

    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.lengths = [len(d) for d in docs]
        self.avg_len = sum(self.lengths) / max(len(docs), 1)
        df = Counter(term for d in docs for term in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for tf, length in zip(self.tf, self.lengths):
            s = 0.0
            for term in query:
                if f := tf.get(term):
                    norm = f + self.k1 * (1 - self.b + self.b * length / self.avg_len)
                    s += self.idf[term] * f * (self.k1 + 1) / norm
            out.append(s)
        return out


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def _rrf(rankings: Iterable[list[str]], k: int = 60) -> dict[str, float]:
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, name in enumerate(ranking, start=1):
            fused[name] = fused.get(name, 0.0) + 1.0 / (k + rank)
    return fused


# ---------------------------------------------------------------------------
# 3. The index: search, expand along joins, render
# ---------------------------------------------------------------------------


class SchemaIndex:
    def __init__(self, tables: list[Table], embed: Embedder | None = None):
        self.tables = {t.name: t for t in tables}
        self._names = list(self.tables)
        docs = [self.tables[n].document() for n in self._names]
        self._bm25 = BM25([tokenize(d) for d in docs])
        self._embed = embed
        # Table vectors are computed ONCE at build time; only the question is embedded per call.
        self._vectors = embed(docs, "RETRIEVAL_DOCUMENT") if embed and docs else None

    @classmethod
    def from_db(cls, db_path: Path = settings.db_path, embed: Embedder | None = None) -> SchemaIndex:
        return cls(introspect(db_path), embed)

    def search(self, question: str) -> list[tuple[str, float]]:
        """Rank ALL tables for a question, best first. Only tables with some
        evidence (a lexical hit or a semantic match) are returned."""
        lexical = dict(zip(self._names, self._bm25.scores(tokenize(question))))
        rankings = [[n for n in sorted(lexical, key=lexical.get, reverse=True) if lexical[n] > 0]]
        if self._vectors is not None:
            q = self._embed([question], "RETRIEVAL_QUERY")[0]
            semantic = {n: _cosine(q, v) for n, v in zip(self._names, self._vectors)}
            rankings.append(sorted(semantic, key=semantic.get, reverse=True))
        fused = _rrf(rankings)
        return sorted(fused.items(), key=lambda kv: kv[1], reverse=True)

    def retrieve(self, question: str, k: int = settings.schema_top_k, min_relative: float = 0.75) -> list[Table]:
        """Top-k tables for the question, plus whatever tables are needed to join them.

        `min_relative` drops tables whose fused score is far below the best one:
        a table matched by BOTH searches scores ~2/61, one matched by only the
        (always-ranking) semantic search ~1/63, so weak semantic-only guesses fall away.
        """
        if len(self.tables) <= k:
            return list(self.tables.values())  # small schema: just send everything
        ranked = self.search(question)
        if not ranked:  # nothing matched at all: let the agent explore with tools (CP4)
            return []
        best = ranked[0][1]
        picked = [name for name, score in ranked[:k] if score >= min_relative * best]
        return [self.tables[n] for n in self._connect(picked)]

    def _connect(self, picked: list[str]) -> list[str]:
        """Add bridge tables. customers + transactions can't join directly;
        the shortest path customers -> accounts -> transactions adds `accounts`."""
        result = list(picked)
        for i, a in enumerate(picked):
            for b in picked[i + 1:]:
                for hop in self._path(a, b)[1:-1]:
                    if hop not in result:
                        result.append(hop)
        return result

    def _path(self, start: str, goal: str, max_hops: int = 3) -> list[str]:
        """Breadth-first search over the join graph = shortest join path."""
        queue, seen = deque([[start]]), {start}
        while queue:
            path = queue.popleft()
            if path[-1] == goal:
                return path
            if len(path) > max_hops:
                continue
            for _, other, _, _ in self.tables[path[-1]].joins:
                if other not in seen and other in self.tables:
                    seen.add(other)
                    queue.append(path + [other])
        return []

    def render(self, tables: list[Table]) -> str:
        """Schema cards + the join conditions between the chosen tables."""
        names = {t.name for t in tables}
        joins = sorted({
            " = ".join(sorted([f"{t.name}.{col}", f"{other}.{other_col}"])) + ("  (inferred)" if inferred else "")
            for t in tables for col, other, other_col, inferred in t.joins if other in names})
        text = "\n\n".join(t.render() for t in tables)
        return text + ("\n\nJOINS:\n" + "\n".join(f"  {j}" for j in joins) if joins else "")


def gemini_embedder(model: str = settings.gemini_embed_model) -> Embedder:
    """Embedder backed by the Gemini API. task_type matters: documents and
    queries are embedded asymmetrically, which improves retrieval quality."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=settings.gemini_api_key)

    def embed(texts: list[str], task_type: str) -> list[list[float]]:
        response = client.models.embed_content(
            model=model, contents=texts, config=types.EmbedContentConfig(task_type=task_type))
        return [e.values for e in response.embeddings]

    return embed


def build_index(db_path: Path = settings.db_path, provider: str | None = None) -> SchemaIndex:
    """Hybrid search with Gemini embeddings when Gemini is the provider and a key is set,
    otherwise lexical-only. In local mode (Ollama) nothing about the schema leaves the machine."""
    use_gemini = (provider or settings.llm_provider) == "gemini" and settings.gemini_api_key
    return SchemaIndex.from_db(db_path, gemini_embedder() if use_gemini else None)


def main() -> None:
    parser = argparse.ArgumentParser(description="Show which schema the agent would see for a question.")
    parser.add_argument("question")
    parser.add_argument("-k", type=int, default=settings.schema_top_k)
    args = parser.parse_args()

    index = build_index()
    mode = "hybrid (BM25 + Gemini embeddings)" if settings.gemini_api_key else "lexical (BM25 only - no API key)"
    print(f"Search mode: {mode}\nRanking:")
    for name, score in index.search(args.question):
        print(f"  {name:<20} {score:.4f}")
    tables = index.retrieve(args.question, args.k)
    print(f"\nSchema sent to the LLM ({len(tables)}/{len(index.tables)} tables):\n")
    print(index.render(tables) or "(nothing matched - the agent will explore with tools)")


if __name__ == "__main__":
    main()
