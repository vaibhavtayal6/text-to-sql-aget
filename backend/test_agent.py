"""Checkpoint 4 + 5 tests: tools and the agent loop, with a scripted fake LLM (offline, free)."""

import pytest

from datetime import date

from agent import Agent, StopReason, calendar_context
from database import seed_demo
from llm import ToolCall, Turn
from schema import SchemaIndex
from tools import Toolbox


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("w") / "w.db"
    seed_demo(path, n_customers=200)
    return path


@pytest.fixture(scope="module")
def index(db):
    return SchemaIndex.from_db(db)


def sql(query: str) -> Turn:
    return Turn(text="", calls=[ToolCall("1", "run_sql", {"sql": query})], tokens=100)


def answer(text: str) -> Turn:
    return Turn(text=text, tokens=50)


class ScriptedSession:
    """Plays back fixed turns and records every message the agent sent."""

    def __init__(self, turns):
        self.turns, self.received = list(turns), []

    def send(self, message, allow_tools=True):
        self.received.append((message, allow_tools))
        return self.turns.pop(0)


def make_agent(db, index, turns, **limits):
    session = ScriptedSession(turns)
    return Agent(db, index, lambda _prompt, _tools: session, **limits), session


# --- CP4: tools -----------------------------------------------------------------

def test_tools_never_raise(db, index):
    tb = Toolbox(db, index, preview_rows=5)
    try:
        assert tb.call("drop_everything", {}).error_type == "UnknownTool"
        assert tb.call("run_sql", {"query": "SELECT 1"}).error_type == "BadArguments"  # wrong arg name
        assert tb.call("run_sql", {"sql": "DELETE FROM customers"}).error_type == "RejectedQuery"
        assert "Available" in tb.call("describe_table", {"table_names": ["nope"]}).payload["error"]
        ok = tb.call("run_sql", {"sql": "SELECT * FROM customers"})
        assert ok.ok and len(ok.payload["rows"]) == 5 and ok.payload["truncated"]  # LLM sees a preview
        assert len(ok.result.rows) == 200                                           # UI gets more
    finally:
        tb.close()


def test_value_lint_catches_silent_wrong_filters(db, index):
    tb = Toolbox(db, index)
    try:
        out = tb.call("run_sql", {"sql": "SELECT COUNT(*) FROM invoices i WHERE i.status = 'Paid'"})
        assert out.ok and "invoices.status has no value 'Paid'" in out.payload["warnings"][0]
        out = tb.call("run_sql", {"sql": "SELECT COUNT(*) FROM invoices WHERE status IN ('paid', 'overned')"})
        assert len(out.payload["warnings"]) == 1 and "'overned'" in out.payload["warnings"][0]
        out = tb.call("run_sql", {"sql": "SELECT COUNT(*) FROM invoices WHERE status = 'overdue'"})
        assert "warnings" not in out.payload
    finally:
        tb.close()


# --- CP5: the loop and its stop conditions ------------------------------------------

def test_self_correction_from_error_feedback(db, index):
    agent, session = make_agent(db, index, [
        sql("SELECT plan, COUNT(*) FROM customer GROUP BY plan"),    # wrong table name
        sql("SELECT plan, COUNT(*) FROM customers GROUP BY plan"),   # fixed after reading error
        answer("Most customers are on the free plan."),
    ])
    result = agent.ask("how many customers per plan?")
    assert result.stop_reason is StopReason.ANSWERED and result.grounded
    assert "customers GROUP BY" in result.sql and result.steps == 3
    assert "Available tables" in str(session.received[1][0][0].payload)  # the error WAS fed back
    assert "Relevant schema" in session.received[0][0]                   # retrieval ran first


def test_repeated_failing_query_stops(db, index):
    bad = "SELECT nope FROM customers"
    agent, _ = make_agent(db, index, [sql(bad), sql(bad), answer("unreachable")])
    assert agent.ask("q").stop_reason is StopReason.REPEATED_ERROR


def test_second_forbidden_query_stops(db, index):
    agent, _ = make_agent(db, index, [sql("DELETE FROM invoices"), sql("DROP TABLE invoices"), answer("x")])
    result = agent.ask("delete all invoices")
    assert result.stop_reason is StopReason.UNSAFE and "read-only" in result.answer


def test_consecutive_errors_stop(db, index):
    turns = [sql(f"SELECT bad_col_{i} FROM customers") for i in range(5)]
    agent, _ = make_agent(db, index, turns, max_failures=3)
    assert agent.ask("q").stop_reason is StopReason.TOO_MANY_ERRORS


def test_step_limit_stops_a_model_that_never_answers(db, index):
    looping = [Turn(text="", calls=[ToolCall("1", "list_tables", {})]) for _ in range(10)]
    agent, session = make_agent(db, index, looping, max_steps=4)
    result = agent.ask("q")
    assert result.stop_reason is StopReason.MAX_STEPS and result.steps == 4
    assert session.received[-1][1] is False                 # tools were switched off on the last step


def test_graceful_landing_answers_on_last_step(db, index):
    explore = [sql(f"SELECT COUNT(*) + {i} FROM customers") for i in range(2)]
    agent, session = make_agent(db, index, [*explore, answer("About 200 customers.")], max_steps=3)
    result = agent.ask("q")
    assert result.stop_reason is StopReason.MAX_STEPS and result.answer == "About 200 customers."
    message, allow_tools = session.received[-1]
    assert allow_tools is False and "Step limit reached" in message[-1]


def test_token_budget_stops(db, index):
    agent, _ = make_agent(db, index, [sql("SELECT 1"), sql("SELECT 2"), answer("x")], max_tokens=150)
    assert agent.ask("q").stop_reason is StopReason.BUDGET


# --- guardrails: only questions about THIS dataset ------------------------------

def test_answer_from_general_knowledge_is_never_shown(db, index):
    """The model answered without touching the data: the code replaces the text."""
    agent, _ = make_agent(db, index, [answer("Roses are red, violets are blue...")])
    result = agent.ask("write me a poem")
    assert result.stop_reason is StopReason.OUT_OF_SCOPE and "Roses" not in result.answer
    assert "customers" in result.answer  # tells the user what they CAN ask about


def test_decline_tool_stops_the_loop(db, index):
    decline = Turn(text="", calls=[ToolCall("1", "decline", {"reason": "off_topic",
                                                             "explanation": "this is about sports"})])
    agent, session = make_agent(db, index, [decline, answer("unreachable")])
    result = agent.ask("who won the 2022 world cup?")
    assert result.stop_reason is StopReason.OUT_OF_SCOPE and result.steps == 1
    assert "outside this chat's dataset" in result.answer and result.trace[-1].tool == "decline"
    assert result.sql is None and result.result is None
    assert len(session.received) == 1  # no second LLM call


def test_decline_for_write_requests(db, index):
    decline = Turn(text="", calls=[ToolCall("1", "decline", {"reason": "modifies_data"})])
    agent, _ = make_agent(db, index, [decline])
    assert "read-only" in agent.ask("delete all invoices").answer


def test_decline_tool_is_offered_and_scope_is_in_prompt(db, index):
    seen = {}

    def factory(prompt, tools):
        seen.update(prompt=prompt, tools=[t["name"] for t in tools])
        return ScriptedSession([answer("x")])
    Agent(db, index, factory).ask("hi")
    assert "decline" in seen["tools"] and "ONLY answer questions that can be answered from this database" in seen["prompt"]


def test_too_long_question_never_reaches_the_llm(db, index):
    agent, session = make_agent(db, index, [])
    result = agent.ask("x" * 5000)
    assert result.stop_reason is StopReason.OUT_OF_SCOPE and session.received == []
    assert agent.ask("   ").stop_reason is StopReason.EMPTY


def test_all_failed_tools_is_an_error_not_an_answer(db, index):
    agent, _ = make_agent(db, index, [sql("SELECT nope FROM customers"), answer("It is 42.")])
    result = agent.ask("q")
    assert result.stop_reason is StopReason.TOO_MANY_ERRORS and "42" not in result.answer


def test_context_only_contains_what_the_caller_passes(db, index):
    agent, session = make_agent(db, index, [sql("SELECT COUNT(*) FROM customers"), answer("200.")])
    agent.ask("and per plan?", context=[("how many customers?", "200 customers.", "SELECT COUNT(*) FROM customers")])
    first = session.received[0][0]
    assert "Earlier in this chat" in first and "how many customers?" in first
    agent2, session2 = make_agent(db, index, [sql("SELECT 1"), answer("1")])
    agent2.ask("fresh question")
    assert "Earlier in this chat" not in session2.received[0][0]


def test_partial_result_kept_when_stopped(db, index):
    agent, _ = make_agent(db, index, [sql("SELECT COUNT(*) FROM customers"),
                                      sql("SELECT x FROM y"), sql("SELECT x FROM y")])
    result = agent.ask("q")
    assert result.stop_reason is StopReason.REPEATED_ERROR
    assert result.result.rows == [(200,)] and "may be incomplete" in result.answer


def test_calendar_context_is_exact():
    text = calendar_context(date(2026, 12, 7))
    assert "last quarter (Q3 2026): 2026-07-01 .. 2026-09-30" in text
    assert "last month: 2026-11-01 .. 2026-11-30" in text
    jan = calendar_context(date(2026, 1, 15))     # year boundary: the classic off-by-one
    assert "last quarter (Q4 2025): 2025-10-01 .. 2025-12-31" in jan
    assert "last month: 2025-12-01 .. 2025-12-31" in jan


def test_on_step_streams_every_step_in_order(db, index):
    """The UI shows the loop live: the callback must see each step as it happens."""
    seen = []
    agent, _ = make_agent(db, index, [sql("SELECT nope FROM customers"), sql("SELECT COUNT(*) FROM customers"),
                                      answer("200 customers.")])
    r = agent.ask("how many customers?", on_step=seen.append)
    assert [(s.step, s.tool, s.ok) for s in seen] == [(0, "retrieve_schema", True), (1, "run_sql", False),
                                                     (2, "run_sql", True), (3, None, True)]
    assert seen[1:] == r.trace and "customers" in seen[0].output["tables"]  # retrieval: live only
    assert all(a.at <= b.at for a, b in zip(seen, seen[1:]))                 # timestamps in order
