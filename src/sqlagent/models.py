"""Provider adapters. Each keeps the conversation in its provider's native format and exposes the same tiny API:

    session = model.start(system, question, tools)
    turn = session.send()                # first model turn
    turn = session.send(tool_results)    # after executing turn.tool_calls

so the agent loop never touches vendor message formats.
"""

import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

from .tools import Tool


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass
class Turn:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class Session(Protocol):
    def send(self, results: list[ToolResult] | None = None) -> Turn: ...


class Model(Protocol):
    name: str

    def start(self, system: str, question: str, tools: list[Tool]) -> Session: ...


# --- Anthropic ---------------------------------------------------------------------------------------------------


class AnthropicModel:
    def __init__(self, model: str, client: Any = None, max_tokens: int = 2048) -> None:
        if client is None:
            from anthropic import Anthropic

            client = Anthropic()
        self.name, self.client, self.max_tokens = f"anthropic/{model}", client, max_tokens
        self._model = model

    def start(self, system: str, question: str, tools: list[Tool]) -> Session:
        return _AnthropicSession(self, system, question, tools)


class _AnthropicSession:
    def __init__(self, model: AnthropicModel, system: str, question: str, tools: list[Tool]) -> None:
        self.m, self.system = model, system
        self.tools = [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools]
        self.messages: list[dict[str, Any]] = [{"role": "user", "content": question}]

    def send(self, results: list[ToolResult] | None = None) -> Turn:
        if results:
            self.messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content, "is_error": r.is_error}
                        for r in results
                    ],
                }
            )
        resp = self.m.client.messages.create(
            model=self.m._model, max_tokens=self.m.max_tokens, system=self.system, tools=self.tools,
            messages=self.messages,
        )  # fmt: skip
        self.messages.append({"role": "assistant", "content": resp.content})
        return Turn(
            text="".join(b.text for b in resp.content if b.type == "text"),
            tool_calls=[ToolCall(b.id, b.name, dict(b.input)) for b in resp.content if b.type == "tool_use"],
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
        )


# --- OpenAI ------------------------------------------------------------------------------------------------------


class OpenAIModel:
    def __init__(self, model: str, client: Any = None) -> None:
        if client is None:
            from openai import OpenAI

            client = OpenAI()
        self.name, self.client, self._model = f"openai/{model}", client, model

    def start(self, system: str, question: str, tools: list[Tool]) -> Session:
        return _OpenAISession(self, system, question, tools)


class _OpenAISession:
    def __init__(self, model: OpenAIModel, system: str, question: str, tools: list[Tool]) -> None:
        self.m = model
        self.tools = [
            {
                "type": "function",
                "function": {"name": t.name, "description": t.description, "parameters": t.input_schema},
            }
            for t in tools
        ]
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": question},
        ]

    def send(self, results: list[ToolResult] | None = None) -> Turn:
        for r in results or []:
            self.messages.append({"role": "tool", "tool_call_id": r.call_id, "content": r.content})
        resp = self.m.client.chat.completions.create(model=self.m._model, messages=self.messages, tools=self.tools)
        msg = resp.choices[0].message
        calls = msg.tool_calls or []
        self.messages.append(
            {
                "role": "assistant",
                "content": msg.content,
                **(
                    {"tool_calls": [{"id": c.id, "type": "function",
                                     "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                    for c in calls]}
                    if calls else {}
                ),
            }
        )  # fmt: skip
        parsed = []
        for c in calls:
            try:
                args = json.loads(c.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"__invalid_json__": c.function.arguments}
            parsed.append(ToolCall(c.id, c.function.name, args))
        usage = resp.usage
        return Turn(
            text=msg.content or "",
            tool_calls=parsed,
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
        )


_API_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}


def build_model(spec: str) -> Model:
    """`spec` is "anthropic/<model>" or "openai/<model>"."""
    provider, _, name = spec.partition("/")
    if provider not in _API_KEY_ENV or not name:
        raise ValueError(f"Unknown model '{spec}'. Use 'anthropic/<model>' or 'openai/<model>'.")
    # Fail before the first request: the Anthropic SDK only notices a missing key when it calls the API.
    if not os.environ.get(_API_KEY_ENV[provider]):
        raise ValueError(f"{_API_KEY_ENV[provider]} is not set.")
    return AnthropicModel(name) if provider == "anthropic" else OpenAIModel(name)
