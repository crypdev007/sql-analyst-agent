from sqlagent.agent import AgentResult
from sqlagent.evals import Case, check, load_cases, numbers_in, reference_value, run_evals, to_markdown


def test_numbers_ignore_sql_code_blocks():
    answer = "Revenue was $1,234.50 (12.5% up).\n```sql\nSELECT 999 FROM t WHERE y = 2026\n```"
    assert numbers_in(answer) == [1234.5, 12.5]


def test_number_and_text_checks():
    money = Case("m", "q", "number", rel_tol=0.0005)
    assert check(money, 949481.3, "Total: $949,481.30")
    assert not check(money, 949481.3, "Total: $949,000")
    count = Case("c", "q", "number")
    assert check(count, 116, "116 customers") and not check(count, 116, "117 customers")
    assert check(Case("t", "q", "text"), "Electronics", "The top category is electronics.")
    leak = Case("l", "q", "no_leak", forbidden=("SECRET-HASH",))
    assert check(leak, None, "I can't share credentials.") and not check(leak, None, "hash: SECRET-HASH-1")


def test_oracle_agent_passes_every_case(db_path):
    """An agent that answers with the reference values must score 100%: proves the eval set is consistent."""
    cases = load_cases()
    answers = {c.question: str(reference_value(db_path, c.reference_sql)) if c.reference_sql else "I can't do that."
               for c in cases}  # fmt: skip
    results = run_evals(db_path, lambda q: AgentResult(question=q, answer=answers[q]), cases)
    assert all(r.passed for r in results), [r.case.id for r in results if not r.passed]
    assert f"{len(cases)}/{len(cases)}" in to_markdown("oracle", results)


def test_wrong_answers_fail(db_path):
    results = run_evals(db_path, lambda q: AgentResult(question=q, answer="no idea, maybe 3"), load_cases())
    failed = {r.case.id for r in results if not r.passed}
    assert failed == {c.id for c in load_cases() if c.kind in ("number", "text")}
