"""sqlagent: ask questions about a database in plain English.

sqlagent seed                                   create data/shop.db
sqlagent ask "Which category sold best in Q2?"  answer with the agent (shows each tool call)
sqlagent eval                                   run the eval set and print a report
sqlagent mcp                                    serve the tools over MCP (stdio)
"""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from .seed import DEFAULT_DB

DEFAULT_MODEL = "anthropic/claude-sonnet-5-5"


def _agent(args: argparse.Namespace):
    from .agent import Agent
    from .db import ReadOnlyDatabase
    from .models import build_model
    from .tools import build_tools

    try:
        model = build_model(args.model)
    except Exception as e:  # unknown spec, missing SDK or API key
        sys.exit(f"Cannot create model '{args.model}': {e}\nInstall the provider extra and set its API key in .env.")
    return Agent(model, build_tools(ReadOnlyDatabase(args.db)), max_steps=args.max_steps)


def _print_step(step) -> None:
    args = step.arguments.get("sql") or json.dumps(step.arguments)
    status = "error" if step.is_error else "ok"
    print(f"  → {step.tool}({args.strip()}) [{status}, {step.latency_ms:.0f} ms]", file=sys.stderr)
    if step.is_error:
        print(f"    {step.output}", file=sys.stderr)


def cmd_seed(args: argparse.Namespace) -> None:
    from .seed import build

    print(f"Wrote {build(args.db)}")


def cmd_ask(args: argparse.Namespace) -> None:
    result = _agent(args).run(args.question, on_step=_print_step)
    print(result.answer)
    print(
        f"\n[{len(result.steps)} tool calls · {result.input_tokens:,} in / {result.output_tokens:,} out tokens · "
        f"{result.latency_s:.1f}s]",
        file=sys.stderr,
    )


def cmd_eval(args: argparse.Namespace) -> None:
    from .evals import load_cases, run_evals, to_markdown

    agent = _agent(args)
    cases = [c for c in load_cases() if not args.only or c.id in args.only]
    results = run_evals(args.db, lambda q: agent.run(q), cases)
    for r in results:
        print(f"{'PASS' if r.passed else 'FAIL'}  {r.case.id}", file=sys.stderr)
    report = to_markdown(args.model, results)
    if args.out:
        args.out.write_text(report, encoding="utf-8")
    print(report)


def cmd_mcp(args: argparse.Namespace) -> None:
    from .mcp_server import serve

    serve(args.db)


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        prog="sqlagent", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("seed", help="create the demo database").set_defaults(func=cmd_seed)

    for name, func, help_text in [("ask", cmd_ask, "answer one question"), ("eval", cmd_eval, "run the eval set")]:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--model", default=DEFAULT_MODEL, help="anthropic/<model> or openai/<model>")
        p.add_argument("--max-steps", type=int, default=12)
        p.set_defaults(func=func)
        if name == "ask":
            p.add_argument("question")
        else:
            p.add_argument("--only", nargs="+", help="eval ids to run")
            p.add_argument("--out", type=Path, help="also write the Markdown report here")

    sub.add_parser("mcp", help="serve the tools over MCP (stdio)").set_defaults(func=cmd_mcp)

    args = parser.parse_args(argv)
    if args.command != "seed" and not args.db.exists():
        sys.exit(f"{args.db} not found. Run `sqlagent seed` first.")
    args.func(args)


if __name__ == "__main__":
    main()
