import json
from types import SimpleNamespace

from sqlagent.agent import Agent
from sqlagent.models import AnthropicModel, OpenAIModel, ToolCall, Turn
from sqlagent.tools import build_tools


class ScriptedModel:
    """Plays back a fixed list of turns and records the tool results it receives."""

    name = "scripted"

    def __init__(self, turns):
        self.turns, self.received = list(turns), []

    def start(self, system, question, tools):
        self.tool_names = [t.name for t in tools]
        return self

    def send(self, results=None):
        if results:
            self.received.append(results)
        return self.turns.pop(0)


def test_agent_runs_tools_until_it_answers(db):
    model = ScriptedModel(
        [
            Turn("", [ToolCall("1", "list_tables", {})], input_tokens=100, output_tokens=10),
            Turn("", [ToolCall("2", "run_query", {"sql": "SELECT COUNT(*) FROM orders"})], 120, 12),
            Turn("There are 400 orders.", [], 150, 8),
        ]
    )
    result = Agent(model, build_tools(db)).run("How many orders?")
    assert result.answer == "There are 400 orders."
    assert [s.tool for s in result.steps] == ["list_tables", "run_query"]
    assert json.loads(model.received[1][0].content)["rows"] == [[400]]
    assert (result.turns, result.input_tokens, result.output_tokens) == (3, 370, 30)
    assert result.stopped == "answered" and result.tool_errors == 0


def test_errors_are_returned_to_the_model_not_raised(db):
    model = ScriptedModel(
        [
            Turn("", [ToolCall("1", "run_query", {"sql": "DELETE FROM orders"})]),
            Turn("", [ToolCall("2", "no_such_tool", {})]),
            Turn("", [ToolCall("3", "describe_table", {"wrong_arg": "x"})]),
            Turn("", [ToolCall("4", "run_query", {"__invalid_json__": "{oops"})]),
            Turn("I can only read data.", []),
        ]
    )
    result = Agent(model, build_tools(db)).run("Delete everything")
    assert result.tool_errors == 4
    assert all(r[0].is_error and r[0].content.startswith("Error:") for r in model.received)


def test_step_budget_stops_runaway_loops(db):
    loop = [Turn("thinking", [ToolCall(str(i), "list_tables", {})]) for i in range(10)]
    result = Agent(ScriptedModel(loop), build_tools(db), max_steps=3).run("?")
    assert result.stopped == "max_steps"
    assert len(result.steps) == 3


# --- provider adapters against fake SDK clients -------------------------------------------------------------------


def _ns(**kw):
    return SimpleNamespace(**kw)


def _snapshot(kwargs):
    """Copy the message list: adapters keep appending to it after the call returns."""
    return {**kwargs, "messages": list(kwargs["messages"])}


def test_anthropic_adapter_round_trip(db):
    calls = []
    responses = [
        _ns(
            content=[
                _ns(type="text", text="Let me check."),
                _ns(type="tool_use", id="tu_1", name="run_query", input={"sql": "SELECT 1 AS one"}),
            ],
            usage=_ns(input_tokens=50, output_tokens=20),
        ),  # fmt: skip
        _ns(content=[_ns(type="text", text="The answer is 1.")], usage=_ns(input_tokens=80, output_tokens=6)),
    ]
    client = _ns(messages=_ns(create=lambda **kw: calls.append(_snapshot(kw)) or responses[len(calls) - 1]))
    result = Agent(AnthropicModel("claude-test", client=client), build_tools(db)).run("What is one?")

    assert result.answer == "The answer is 1."
    assert calls[0]["tools"][0]["input_schema"]["type"] == "object"
    tool_result = calls[1]["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "tu_1"
    assert json.loads(tool_result["content"])["rows"] == [[1]]
    assert (result.input_tokens, result.output_tokens) == (130, 26)


def test_openai_adapter_round_trip(db):
    calls = []
    call = _ns(id="call_1", function=_ns(name="run_query", arguments='{"sql": "SELECT 2 AS two"}'))

    def response(content, tool_calls, prompt_tokens, completion_tokens):
        message = _ns(content=content, tool_calls=tool_calls)
        return _ns(
            choices=[_ns(message=message)], usage=_ns(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
        )

    responses = [response(None, [call], 40, 9), response("It is 2.", None, 70, 4)]
    client = _ns(
        chat=_ns(completions=_ns(create=lambda **kw: calls.append(_snapshot(kw)) or responses[len(calls) - 1]))
    )
    result = Agent(OpenAIModel("gpt-test", client=client), build_tools(db)).run("What is two?")

    assert result.answer == "It is 2."
    assert calls[0]["tools"][0]["type"] == "function"
    messages = calls[1]["messages"]
    assert messages[-2]["tool_calls"][0]["id"] == "call_1"
    assert messages[-1]["role"] == "tool" and json.loads(messages[-1]["content"])["rows"] == [[2]]


def test_build_model_checks_provider_and_api_key(monkeypatch):
    import pytest

    from sqlagent.models import build_model

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY is not set"):
        build_model("anthropic/claude-sonnet-5-5")
    with pytest.raises(ValueError, match="Unknown model"):
        build_model("mistral/large")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    assert build_model("openai/gpt-test").name == "openai/gpt-test"
