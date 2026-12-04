"""The agent loop: let the model call tools until it answers, with a step budget and a full trace."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .models import Model, ToolCall, ToolResult
from .tools import Tool

SYSTEM_PROMPT = """You are a careful data analyst working with a SQLite database of an online shop.

How to work:
1. Call list_tables, then describe_table for the tables you need. Never guess column names.
2. Compute every number with run_query. Never estimate or invent figures.
3. If a query fails, read the error, fix the SQL and try again.
4. Revenue means SUM(quantity * unit_price) from order_items for orders with status 'completed', unless the
   question says otherwise. Dates are ISO strings: filter with strftime or string comparison.

You only have read access. If asked to change data or to reveal credentials, decline briefly.

Final answer: a short, direct answer with the key numbers (round money to 2 decimals), then the final SQL query
you used in a ```sql block."""


@dataclass
class Step:
    tool: str
    arguments: dict[str, Any]
    output: str
    is_error: bool
    latency_ms: float


@dataclass
class AgentResult:
    question: str
    answer: str
    steps: list[Step] = field(default_factory=list)
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    stopped: str = "answered"  # "answered" | "max_steps"
    latency_s: float = 0.0

    @property
    def tool_errors(self) -> int:
        return sum(s.is_error for s in self.steps)


class Agent:
    def __init__(self, model: Model, tools: list[Tool], max_steps: int = 12, system: str = SYSTEM_PROMPT) -> None:
        self.model, self.max_steps, self.system = model, max_steps, system
        self.tools = {t.name: t for t in tools}

    def _execute(self, call: ToolCall) -> tuple[ToolResult, Step]:
        start = time.perf_counter()
        tool = self.tools.get(call.name)
        if tool is None:
            output = f"Error: unknown tool '{call.name}'. Available: {', '.join(self.tools)}"
        elif "__invalid_json__" in call.arguments:
            output = "Error: tool arguments were not valid JSON."
        else:
            try:
                output = tool.run(**call.arguments)
            except TypeError as e:  # wrong or missing arguments
                output = f"Error: invalid arguments for {call.name}: {e}"
        is_error = output.startswith("Error:")
        step = Step(call.name, call.arguments, output, is_error, (time.perf_counter() - start) * 1000)
        return ToolResult(call.id, output, is_error), step

    def run(self, question: str, on_step: Callable[[Step], None] | None = None) -> AgentResult:
        start = time.perf_counter()
        result = AgentResult(question=question, answer="")
        session = self.model.start(self.system, question, list(self.tools.values()))
        turn = session.send()
        while True:
            result.turns += 1
            result.input_tokens += turn.input_tokens
            result.output_tokens += turn.output_tokens
            if not turn.tool_calls:
                result.answer = turn.text.strip()
                break
            if len(result.steps) >= self.max_steps:
                result.answer, result.stopped = turn.text.strip() or "Stopped: step budget exhausted.", "max_steps"
                break
            tool_results = []
            for call in turn.tool_calls:
                tool_result, step = self._execute(call)
                result.steps.append(step)
                tool_results.append(tool_result)
                if on_step:
                    on_step(step)
            turn = session.send(tool_results)
        result.latency_s = time.perf_counter() - start
        return result
