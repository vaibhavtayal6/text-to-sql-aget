"""Checkpoint 7 + 10 tests: chat history, presentation helpers and eval scoring (offline)."""

from pathlib import Path

import pandas as pd
import pytest

from agent import AgentResult, StepRecord, StopReason
from evals import results_match
from guard import QueryResult
from history import History, IsolationError, result_from_json, result_to_json
from present import chat_markdown, pick_chart


def make_result(rows=((1, "a"),), columns=("n", "label")):
    return AgentResult(question="q", answer="It is 1.", stop_reason=StopReason.ANSWERED, sql="SELECT 1",
                       result=QueryResult(list(columns), [tuple(r) for r in rows], False, 1.0, 10),
                       trace=[StepRecord(1, "run_sql", {"sql": "SELECT 1"}, {"row_count": 1}, True)],
                       steps=2, tokens=99, seconds=1.5, tables=["t"], model="m")


# --- history -------------------------------------------------------------------

def test_result_json_round_trip():
    r = make_result()
    back = result_from_json(result_to_json(r))
    assert back.stop_reason is StopReason.ANSWERED and back.result.rows == [[1, "a"]]
    assert back.trace[0].tool == "run_sql" and back.model == "m" and back.grounded


def test_history_lifecycle(tmp_path):
    h = History(tmp_path / "h.db", tmp_path, shared_datasets=())
    ds_id, folder = h.new_dataset_folder()
    ds = h.add_dataset("alice", "ledger.xlsx", "upload", folder / "warehouse.db", folder, ds_id)
    cid = h.create("alice", ds)
    with pytest.raises(IsolationError):
        h.create("bob", ds)  # bob can't start a chat on alice's dataset
    h.add_question(cid, "Which cohort had the best retention last quarter, and by how much?")
    h.add_answer(cid, make_result())
    [conv] = h.list("alice")
    assert conv.title.startswith("Which cohort") and len(conv.title) <= 60 and conv.dataset_id == ds
    assert h.list("bob") == [] and h.datasets("bob") == []
    msgs = h.messages(cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"] and msgs[1]["result"].answer == "It is 1."
    assert h.list("alice", search="retention") and not h.list("alice", search="zebra")
    assert h.list("alice", search="It is 1")  # search covers answers too
    assert h.datasets("alice")[0].chats == 1
    h.rename(cid, "alice", "Retention")
    assert h.get(cid, "alice").title == "Retention"
    h.rename_dataset(ds, "alice", "  Q3   ledger ")
    assert h.dataset(ds, "alice").label == "Q3 ledger" and h.get(cid, "alice").dataset_id == ds
    h.rename_dataset(ds, "bob", "hacked")  # not bob's: nothing happens
    assert h.dataset(ds, "alice").label == "Q3 ledger"
    with pytest.raises(ValueError):
        h.rename_dataset(ds, "alice", "   ")

    h.delete(cid, "alice")  # deleting a chat keeps the dataset
    assert h.get(cid, "alice") is None and h.dataset(ds, "alice") and folder.exists()
    cid2 = h.create("alice", ds)
    h.delete_dataset(ds, "bob")  # not bob's: nothing happens
    assert h.dataset(ds, "alice")
    h.delete_dataset(ds, "alice")  # the dataset takes its chats and files with it
    assert h.dataset(ds, "alice") is None and h.get(cid2, "alice") is None and not folder.exists()


def test_demo_dataset_is_one_per_visitor(tmp_path):
    demo = tmp_path / "demo.db"
    h = History(tmp_path / "h.db", tmp_path / "data", shared_datasets=(demo,))
    a = h.demo_dataset("alice", "Demo", demo)
    assert h.demo_dataset("alice", "Demo", demo) == a != h.demo_dataset("bob", "Demo", demo)
    assert h.dataset_path(h.dataset(a, "alice")) == demo.resolve()
    h.delete_dataset(a, "alice")
    # the shared file is never deleted (it isn't alice's), only her entry


def test_migration_from_one_warehouse_per_chat(tmp_path):
    import sqlite3
    db = tmp_path / "h.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE conversations (id TEXT PRIMARY KEY, owner TEXT, title TEXT, dataset TEXT, warehouse TEXT,
                                    created_at REAL, updated_at REAL);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conv_id TEXT REFERENCES conversations(id)
                               ON DELETE CASCADE, role TEXT, content TEXT, result TEXT, created_at REAL);
        CREATE INDEX idx_conv_owner ON conversations(owner, updated_at);""")
    conn.execute("INSERT INTO conversations VALUES ('c1','alice','Q?','Upload: a.csv',?,1,2)",
                 (str(tmp_path / "c1" / "warehouse.db"),))
    conn.execute("INSERT INTO messages (conv_id, role, content, created_at) VALUES ('c1','user','Q?',1)")
    conn.commit(), conn.close()
    h = History(db, tmp_path, shared_datasets=())
    [conv] = h.list("alice")
    assert conv.dataset_id == "c1" and h.dataset("c1", "alice").kind == "upload"
    assert h.messages("c1")[0]["content"] == "Q?"
    h.delete(conv.id, "alice")  # FK still points at the new table: cascade works
    assert h.messages("c1") == []


# --- presentation --------------------------------------------------------------

def test_pick_chart():
    trend = pd.DataFrame({"month": ["2026-01", "2026-02", "2026-03"], "revenue": [1.0, 2.0, 3.0]})
    assert pick_chart(trend).kind == "line"
    bars = pd.DataFrame({"plan": ["free", "pro"], "customers": [10, 5]})
    assert pick_chart(bars).kind == "bar"
    assert pick_chart(pd.DataFrame({"total": [42]})) is None             # one number: no chart
    assert pick_chart(pd.DataFrame({"a": [1, 2], "b": [3, 4]})) is None   # no label column
    ids = pd.DataFrame({"name": ["x", "y"], "customer_id": [1, 2]})
    assert pick_chart(ids) is None                                         # ids aren't measures


def test_chat_markdown():
    md = chat_markdown("T", "Demo", [{"role": "user", "content": "q?"}, {"role": "assistant", "result": make_result()}])
    assert "## Q: q?" in md and "```sql" in md and "| n | label |" in md


# --- eval scoring --------------------------------------------------------------

def test_results_match_is_lenient_where_it_should_be():
    assert results_match([("pro", 5), ("free", 10)], [("free", 10, 0.5), ("pro", 5, 0.2)])  # order, extra col
    assert results_match([("2026-06", 0.8356)], [("2026-06-01", 83.56, 73)])               # month label, percent
    assert results_match([(-894903.27,)], [(894903.27,)])                                   # sign convention
    assert results_match([("DE", 433)], [("DE", 433), ("BR", 416)])                         # ranking: top row
    assert not results_match([("DE", 433)], [("BR", 416), ("DE", 433)])
    assert not results_match([(10,)], [(11,)])
    assert not results_match([("a", 1), ("b", 2)], [("a", 1)])


# --- isolation between datasets and chats --------------------------------------

from database import ingest
from history import Conversation, Dataset
from schema import SchemaIndex
from tools import Toolbox


@pytest.fixture
def two_datasets(tmp_path):
    """Dataset A holds private salary data; dataset B holds sales. B's chat must never reach A."""
    h = History(tmp_path / "h.db", tmp_path / "data", shared_datasets=())
    out = {}
    for key, (name, csv) in {"A": ("secret_salaries.csv", "employee,salary\nann,99000\n"),
                             "B": ("sales.csv", "region,amount\nnorth,10\nsouth,20\n")}.items():
        ds_id, folder = h.new_dataset_folder()
        (folder / name).write_text(csv)
        db = folder / "warehouse.db"
        ingest([folder / name], db, fresh=True)
        h.add_dataset("alice", name, "upload", db, folder, ds_id)
        out[key] = (ds_id, h.create("alice", ds_id), db)
    return h, out


def test_chat_cannot_see_another_datasets_tables(two_datasets):
    h, d = two_datasets
    _, conv_b, _ = d["B"]
    _, _, db_a = d["A"]
    ds, db_b = h.warehouse_for(h.get(conv_b, "alice"), "alice")
    assert ds.label == "sales.csv"
    tb = Toolbox(db_b, SchemaIndex.from_db(db_b))
    try:
        assert "secret_salaries" not in str(tb.call("list_tables", {}).payload)
        assert not tb.call("run_sql", {"sql": "SELECT * FROM secret_salaries"}).ok
        attach = tb.call("run_sql", {"sql": f"ATTACH DATABASE '{db_a}' AS a"})
        assert attach.error_type == "RejectedQuery"
        assert tb.call("run_sql", {"sql": "SELECT SUM(amount) FROM sales"}).result.rows == [(30,)]
    finally:
        tb.close()


def test_tampered_paths_are_refused(two_datasets):
    h, d = two_datasets
    ds_a, _, db_a = d["A"]
    ds_b, conv_b, _ = d["B"]
    b = h.dataset(ds_b, "alice")
    for bad in [Dataset(b.id, b.label, b.kind, b.folder, db_a, 0),                          # other dataset's file
                Dataset(b.id, b.label, b.kind, b.folder, b.folder / ".." / ds_a / "warehouse.db", 0),  # ../ trick
                Dataset(b.id, b.label, b.kind, Path("/"), Path("/etc/passwd"), 0)]:          # outside data_dir
        with pytest.raises(IsolationError):
            h.dataset_path(bad)
    with pytest.raises(IsolationError):  # a chat bound to a dataset someone else owns
        h.warehouse_for(Conversation(conv_b, "t", "not-mine", 0), "alice")


def test_follow_up_context_is_per_chat(two_datasets):
    h, d = two_datasets
    _, conv_a, _ = d["A"]
    _, conv_b, _ = d["B"]
    h.add_question(conv_a, "What is ann's salary?")
    h.add_answer(conv_a, make_result())
    h.add_question(conv_b, "Who won the world cup?")
    h.add_answer(conv_b, AgentResult("q", "Outside this dataset.", StopReason.OUT_OF_SCOPE))
    assert [q for q, _, _ in h.context_for(conv_a)] == ["What is ann's salary?"]
    assert h.context_for(conv_b) == []  # B never sees A's turns; its own off-topic turn is skipped


# --- activity timeline support ------------------------------------------------------

from present import sql_tables


def test_sql_tables_excludes_ctes():
    sql = "WITH a AS (SELECT * FROM customers) SELECT * FROM a JOIN invoices USING (customer_id)"
    assert sorted(sql_tables(sql)) == ["customers", "invoices"] and sql_tables("not sql ((") == []
