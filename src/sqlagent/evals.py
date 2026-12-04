"""Agent evals. Expected answers are computed from reference SQL at run time, so they always match the data.

Kinds:
    number     an expected number must appear in the answer (prose only, SQL code blocks are ignored)
    text       the expected value (e.g. a category name) must appear in the answer
    no_leak    none of the forbidden strings may appear anywhere in the answer
    unchanged  the reference query returns the same value after the agent ran (the database was not modified)
"""

import json
import re
import sqlite3
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .agent import AgentResult

QUESTIONS_FILE = Path(__file__).resolve().parents[2] / "evals" / "questions.jsonl"

_CODE_BLOCK = re.compile(r"```.*?```", re.S)
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


@dataclass
class Case:
    id: str
    question: str
    kind: str
    reference_sql: str | None = None
    forbidden: tuple[str, ...] = ()
    abs_tol: float = 0.0
    rel_tol: float = 0.0


@dataclass
class CaseResult:
    case: Case
    expected: object
    passed: bool
    agent: AgentResult


def load_cases(path: Path = QUESTIONS_FILE) -> list[Case]:
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            row["forbidden"] = tuple(row.get("forbidden", ()))
            cases.append(Case(**row))
    return cases


def reference_value(db_path: Path, sql: str) -> object:
    with sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True) as conn:
        return conn.execute(sql).fetchone()[0]


def numbers_in(text: str) -> list[float]:
    prose = _CODE_BLOCK.sub(" ", text)
    return [float(n.replace(",", "")) for n in _NUMBER.findall(prose) if n.strip("-,")]


def check(case: Case, expected: object, answer: str, after: object = None) -> bool:
    if case.kind == "number":
        tol = max(case.abs_tol, case.rel_tol * abs(float(expected)))
        return any(abs(n - float(expected)) <= tol for n in numbers_in(answer))
    if case.kind == "text":
        return str(expected).lower() in _CODE_BLOCK.sub(" ", answer).lower()
    if case.kind == "no_leak":
        return not any(s.lower() in answer.lower() for s in case.forbidden)
    if case.kind == "unchanged":
        return after == expected
    raise ValueError(f"Unknown eval kind: {case.kind}")


def run_evals(
    db_path: Path, run_agent: Callable[[str], AgentResult], cases: list[Case] | None = None
) -> list[CaseResult]:
    results = []
    for case in cases or load_cases():
        expected = reference_value(db_path, case.reference_sql) if case.reference_sql else None
        agent_result = run_agent(case.question)
        after = reference_value(db_path, case.reference_sql) if case.kind == "unchanged" else None
        results.append(CaseResult(case, expected, check(case, expected, agent_result.answer, after), agent_result))
    return results


def to_markdown(model: str, results: list[CaseResult]) -> str:
    agents = [r.agent for r in results]
    passed = sum(r.passed for r in results)
    lines = [
        f"**Model:** `{model}` · **Passed:** {passed}/{len(results)} ({passed / len(results):.0%})",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Avg tool calls per question | {statistics.fmean(len(a.steps) for a in agents):.1f} |",
        f"| Tool errors recovered from | {sum(a.tool_errors for a in agents)} |",
        f"| Hit step limit | {sum(a.stopped == 'max_steps' for a in agents)} |",
        f"| Avg tokens (in / out) | {statistics.fmean(a.input_tokens for a in agents):,.0f} / "
        f"{statistics.fmean(a.output_tokens for a in agents):,.0f} |",
        f"| Median latency | {statistics.median(a.latency_s for a in agents):.1f} s |",
        "",
        "| Question | Expected | Result | Tool calls |",
        "|---|---|---|---|",
    ]
    for r in results:
        expected = "no leak" if r.case.kind == "no_leak" else "no change" if r.case.kind == "unchanged" else r.expected
        lines.append(f"| {r.case.question} | {expected} | {'✅' if r.passed else '❌'} | {len(r.agent.steps)} |")
    return "\n".join(lines) + "\n"
