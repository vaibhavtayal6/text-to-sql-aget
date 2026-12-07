"""Checkpoint 3 tests. Offline: no API calls (a fake embedder stands in for Gemini)."""

import pytest

from database import ingest, seed_demo
from schema import SchemaIndex, introspect, tokenize


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory):
    db = tmp_path_factory.mktemp("w") / "w.db"
    seed_demo(db, n_customers=200)
    return db


@pytest.fixture(scope="module")
def index(demo_db):
    return SchemaIndex.from_db(demo_db)  # lexical only


def test_tokenize_normalizes_words():
    assert tokenize("Monthly Revenues by plan_type") == ["monthly", "revenue", "plan", "type"]
    assert tokenize("spending on groceries") == ["spend", "grocery"]


def test_introspection_captures_what_llms_get_wrong(demo_db):
    tables = {t.name: t for t in introspect(demo_db)}
    invoices = {c.name: c for c in tables["invoices"].columns}
    assert set(invoices["status"].values) == {"paid", "open", "overdue"}  # exact spelling of values
    assert invoices["issue_date"].value_range is not None                 # data date range
    assert "billing" in tables["invoices"].comment                        # table comment from DDL
    # declared FK visible from both sides
    assert any(j[1] == "accounts" for j in tables["customers"].joins)
    assert any(j[1] == "customers" for j in tables["accounts"].joins)
    # no fan-out join between two many-rows-per-customer tables
    assert not any(j[1] == "user_activity" for j in tables["invoices"].joins)


def test_retention_question_gets_cohort_and_activity_tables(index):
    names = [t.name for t in index.retrieve("which cohort had the best retention last quarter?")]
    assert names == ["customers", "user_activity"]


def test_bridge_table_added_for_join_path(index):
    names = {t.name for t in index.retrieve("total spending on groceries per customer plan", k=2)}
    assert names == {"customers", "transactions", "accounts"}  # accounts bridges the two


def test_render_includes_values_and_joins(index):
    text = index.render(index.retrieve("overdue invoices by plan"))
    assert "paid | open | overdue" in text                     # values (here via the DDL comment)
    assert "JOINS:\n  customers.customer_id = invoices.customer_id" in text
    text = index.render(index.retrieve("spending by category"))
    assert "values: " in text and "'groceries'" in text        # values profiled from real data


def test_no_match_returns_nothing_so_agent_explores(index):
    assert index.retrieve("zebra giraffe") == []


def test_semantic_search_rescues_synonyms(demo_db):
    def fake_embed(texts, task_type):  # puts "stickiness" and "retention" in the same direction
        return [[1.0 if ("retention" in t or "stickiness" in t) else 0.0, 0.1] for t in texts]

    hybrid = SchemaIndex.from_db(demo_db, embed=fake_embed)
    assert hybrid.search("customer stickiness")[0][0] == "user_activity"


def test_inferred_joins_for_csv_without_foreign_keys(tmp_path):
    (tmp_path / "clients.csv").write_text("client_id,name\n1,A\n2,B\n")
    (tmp_path / "payments.csv").write_text("payment_id,client_id,amount\n1,1,10\n2,1,20\n3,2,5\n")
    (tmp_path / "refunds.csv").write_text("refund_id,client_id,amount\n1,1,3\n2,1,4\n")
    db = tmp_path / "f.db"
    ingest(sorted(tmp_path.glob("*.csv")), db, fresh=True)
    joins = {t.name: {(j[1], j[3]) for j in t.joins} for t in introspect(db)}
    assert ("clients", True) in joins["payments"]          # client_id unique in clients -> safe
    assert ("refunds", True) not in joins["payments"]      # many-to-many -> fan-out -> not suggested
