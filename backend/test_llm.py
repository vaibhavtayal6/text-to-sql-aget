"""Checkpoint 8 tests: the OpenAI-compatible (Ollama) session, with a fake HTTP server."""

import copy
import json

import pytest

from llm import LLMError, OpenAICompatSession, ToolCall, ToolResult

SPECS = [{"name": "run_sql", "description": "run", "parameters": {"type": "object", "properties": {}}}]


class FakeResponse:
    def __init__(self, data, status=200):
        self.data, self.status = data, status

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")

    def json(self):
        return self.data


def fake_post(replies):
    sent = []

    def post(url, json, timeout):
        sent.append(copy.deepcopy(json))  # snapshot, like real serialization
        return FakeResponse(replies.pop(0))
    return post, sent


def reply(content=None, tool_calls=None, tokens=10):
    return {"choices": [{"message": {"role": "assistant", "content": content, "tool_calls": tool_calls}}],
            "usage": {"total_tokens": tokens}}


def test_tool_round_trip():
    post, sent = fake_post([
        reply(tool_calls=[{"id": "c1", "type": "function",
                           "function": {"name": "run_sql", "arguments": json.dumps({"sql": "SELECT 1"})}}]),
        reply("The answer is 1."),
    ])
    s = OpenAICompatSession("http://x", "m", "SYSTEM", SPECS, post=post)
    turn = s.send("Question?")
    assert turn.calls == [ToolCall("c1", "run_sql", {"sql": "SELECT 1"})] and turn.tokens == 10
    assert sent[0]["messages"][0] == {"role": "system", "content": "SYSTEM"} and sent[0]["tools"]

    turn = s.send([ToolResult(turn.calls[0], {"rows": [[1]]}), "note"], allow_tools=False)
    assert turn.text == "The answer is 1." and not turn.calls
    tool_msg, note = sent[1]["messages"][-2:]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "c1" and json.loads(tool_msg["content"]) == {"rows": [[1]]}
    assert note == {"role": "user", "content": "note"}
    assert "tools" not in sent[1]  # allow_tools=False: the model can only answer in text


def test_dict_arguments_and_bad_json():
    post, _ = fake_post([reply(tool_calls=[
        {"function": {"name": "run_sql", "arguments": {"sql": "SELECT 2"}}},
        {"function": {"name": "run_sql", "arguments": "{not json"}}])])
    calls = OpenAICompatSession("http://x", "m", "S", SPECS, post=post).send("q").calls
    assert calls[0].args == {"sql": "SELECT 2"} and calls[0].id == "call_0"
    assert calls[1].args == {"_raw": "{not json"}  # Toolbox turns this into BadArguments


def test_server_down_is_an_llm_error():
    def post(*a, **k):
        raise ConnectionError("refused")
    with pytest.raises(LLMError, match="ollama pull"):
        OpenAICompatSession("http://x", "m", "S", SPECS, post=post).send("q")
