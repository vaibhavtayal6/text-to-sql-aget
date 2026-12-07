"""Checkpoint 6 - web UI.   Run:  streamlit run app.py

Upload Excel / CSV / Parquet -> ask in plain English -> see the answer, the SQL
that produced it, the result table (straight from the database, never from the
LLM's text), and the agent's step-by-step trace.

Why Streamlit?  Pure Python, file upload and chat widgets built in: the UI is
~150 lines, so it can't hide bugs from the agent code it wraps.

Each browser session gets its OWN temporary warehouse, so two users uploading
different files never see each other's data, and the demo warehouse is never
overwritten by an upload.
"""

from __future__ import annotations

import hashlib
import tempfile
from contextlib import closing
from pathlib import Path

import pandas as pd
import streamlit as st

from agent import Agent, AgentResult, StopReason
from config import settings
from database import SUPPORTED_SUFFIXES, connect, describe, ingest, seed_demo
from llm import LLMError, gemini_session_factory
from schema import build_index

DEMO_QUESTIONS = [
    "Which cohort had the best retention last quarter?",
    "Total spending on groceries per customer plan this year",
    "Which acquisition channel brings the customers with the most overdue invoices?",
    "Monthly invoiced revenue over the last 6 months",
]

st.set_page_config(page_title="Text-to-SQL Analyst", page_icon="📊", layout="wide")


# ---------------------------------------------------------------------------
# Cached resources: built once, reused across reruns (Streamlit reruns the whole
# script on every click, so anything expensive must be cached).
# ---------------------------------------------------------------------------

@st.cache_resource(show_spinner="Reading the schema and indexing tables...")
def get_index(db_path: str, version: float):
    """`version` (file mtime) is part of the cache key, so new data -> new index."""
    return build_index(Path(db_path))


@st.cache_resource
def get_session_factory():
    return gemini_session_factory()


def workspace() -> Path:
    if "workspace" not in st.session_state:
        st.session_state.workspace = Path(tempfile.mkdtemp(prefix="t2s_"))
    return st.session_state.workspace


def load_uploads(files) -> Path:
    """Write uploads to this session's folder and build a fresh warehouse from them.
    Content-hashed: re-running the script with the same files doesn't reload."""
    digest = hashlib.sha256(b"".join(f.name.encode() + f.getvalue() for f in files)).hexdigest()[:16]
    db = workspace() / f"upload_{digest}.db"
    if db.exists():
        return db
    folder = workspace() / digest
    folder.mkdir(exist_ok=True)
    paths = []
    for f in files:
        path = folder / Path(f.name).name  # .name drops any directory part: no path traversal
        path.write_bytes(f.getvalue())
        paths.append(path)
    try:
        ingest(paths, db, fresh=True)
    except Exception:
        db.unlink(missing_ok=True)  # never leave a half-built warehouse behind
        raise
    return db


def demo_db() -> Path:
    if not settings.db_path.exists():
        with st.spinner("Building the demo dataset..."):
            seed_demo(settings.db_path)
    return settings.db_path


def preview(db: Path, table: str) -> pd.DataFrame:
    with closing(connect(db)) as conn:
        return pd.read_sql(f'SELECT * FROM "{table}" LIMIT 20', conn)


def to_frame(r: AgentResult) -> pd.DataFrame:
    # SQL results may repeat a column name (SELECT a.amount, b.amount): make them unique.
    seen: dict[str, int] = {}
    cols = []
    for c in r.result.columns:
        seen[c] = seen.get(c, 0) + 1
        cols.append(c if seen[c] == 1 else f"{c}_{seen[c]}")
    frame = pd.DataFrame(r.result.rows, columns=cols)
    for c in frame.columns:  # SQLite allows mixed types per column; the table widget doesn't
        if frame[c].dtype == object and frame[c].map(type).nunique() > 1:
            frame[c] = frame[c].astype(str)
    return frame


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def render_result(r: AgentResult, key: str) -> None:
    if r.stop_reason is StopReason.ANSWERED:
        st.markdown(r.answer)
        if not r.grounded:
            st.caption("⚠️ This answer is not backed by a query that ran. Treat it with care.")
    else:
        st.warning(r.answer)

    if r.sql:
        st.code(r.sql.strip(), language="sql")
    if r.result is not None:
        frame = to_frame(r)
        st.dataframe(frame, hide_index=True, width="stretch")
        if r.result.truncated:
            st.caption(f"Showing the first {len(frame)} rows (row limit).")
        st.download_button("Download CSV", frame.to_csv(index=False), "result.csv", "text/csv", key=f"dl_{key}")

    st.caption(f"{r.steps} steps · {r.tokens:,} tokens · {r.seconds}s · stop reason: `{r.stop_reason.value}`")
    with st.expander("How the agent got here (the loop, step by step)"):
        for s in r.trace:
            if s.tool is None:
                st.markdown(f"**Step {s.step} → final answer** (no tool call, so the loop stops)")
                continue
            st.markdown(f"**Step {s.step} → `{s.tool}`** {'✅' if s.ok else '❌'}")
            if "sql" in s.args:
                st.code(s.args["sql"].strip(), language="sql")
            elif s.args:
                st.json(s.args)
            if not s.ok:
                st.error(s.output.get("message") or s.output.get("error"))
            elif "rows" in s.output:
                st.caption(f"returned {s.output['row_count']} row(s)")


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

with st.sidebar:
    st.header("1 · Your data")
    source = st.radio("Dataset", ["Upload files", "Demo dataset (SaaS + finance)"], label_visibility="collapsed")
    db: Path | None = None
    if source == "Upload files":
        files = st.file_uploader("Excel, CSV or Parquet. Each file (or Excel sheet) becomes a table.",
                                 type=sorted(s.lstrip(".") for s in SUPPORTED_SUFFIXES),
                                 accept_multiple_files=True)
        if files:
            try:
                with st.spinner("Loading and cleaning your files..."):
                    db = load_uploads(files)
            except Exception as e:  # unreadable file, bad format...
                st.error(f"Could not load the files: {e}")
    else:
        db = demo_db()

    st.header("2 · Model")
    if settings.gemini_api_key:
        st.success(f"Gemini key found\n\nModel: `{settings.gemini_model}`\n\n"
                   f"Fallbacks: {', '.join(f'`{m}`' for m in settings.gemini_fallback_models)}")
    else:
        st.error("GEMINI_API_KEY is missing. Copy `.env.example` to `.env`, add your key, restart.")
    st.caption(f"Safety: read-only · single SELECT · ≤{settings.max_rows} rows · "
               f"≤{settings.query_timeout_s:g}s per query · ≤{settings.agent_max_steps} agent steps")

st.title("📊 Text-to-SQL Analyst")
st.caption("Ask in plain English → Gemini writes SQL → it runs read-only in a sandbox → "
           "you get the answer, the SQL and the data.")

if db is None:
    st.info("⬅️ Upload one or more Excel/CSV files (for example a bank statement, ledger or invoices), "
            "or pick the demo dataset.")
    st.stop()

# New dataset -> new conversation (old answers would refer to other tables).
if st.session_state.get("db") != str(db):
    st.session_state.db, st.session_state.messages = str(db), []
messages: list[dict] = st.session_state.messages

tables = describe(db)
with st.expander(f"Tables in this dataset ({len(tables)})", expanded=not messages):
    for tab, name in zip(st.tabs(list(tables)), tables):
        with tab:
            st.caption(f"`{name}` · {tables[name]:,} rows (first 20 shown)")
            st.dataframe(preview(db, name), hide_index=True, width="stretch")

if not messages and source != "Upload files":
    st.write("Try one:")
    for col, q in zip(st.columns(len(DEMO_QUESTIONS)), DEMO_QUESTIONS):
        if col.button(q, width="stretch"):
            st.session_state.pending = q

for i, msg in enumerate(messages):
    with st.chat_message(msg["role"]):
        if msg["role"] == "user":
            st.markdown(msg["content"])
        else:
            render_result(msg["result"], key=str(i))

question = st.chat_input("Ask a question about your data") or st.session_state.pop("pending", None)
if question:
    messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        try:
            agent = Agent(db, get_index(str(db), db.stat().st_mtime), get_session_factory())
        except LLMError as e:
            st.error(str(e))
            st.stop()
        with st.spinner("Finding tables → writing SQL → running it safely..."):
            result = agent.ask(question)
        render_result(result, key=str(len(messages)))
    messages.append({"role": "assistant", "result": result})
