import argparse
import asyncio
import logging
import os
import traceback

from dotenv import load_dotenv
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from refund_agent.agent import run_request
from refund_agent.config import DEFAULT_DATABASE_URL
from refund_agent.errors import USER_MESSAGES
from refund_agent.mcp_server import VARIANTS
from refund_agent.models import RunOutcome


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="refund-agent", description="Ask the refund agent.")
    parser.add_argument("message")
    parser.add_argument("--email", required=True)
    parser.add_argument("--variant", choices=VARIANTS, default="guarded")
    parser.add_argument("--debug", action="store_true")
    return parser


def print_outcome(console: Console, outcome: RunOutcome) -> None:
    console.print(f"request [bold]{outcome.request_id}[/bold]")
    for call in outcome.tool_calls:
        code = f" ({call.code})" if call.code else ""
        console.print(escape(f"  {call.name} {call.args} → {call.status}{code}"))
    if outcome.error:
        console.print(escape(USER_MESSAGES[outcome.error]))
        return
    decision = outcome.decision
    table = Table("sku", "qty", "outcome", "clauses")
    for item in decision.items:
        table.add_row(
            escape(item.sku),
            escape(str(item.quantity)),
            escape(item.outcome),
            escape(", ".join(item.clauses)),
        )
    console.print(table)
    if decision.refund_ids:
        console.print("refunds: " + ", ".join(decision.refund_ids))
    console.print(escape(decision.customer_message))


def setup_logging(debug: bool) -> None:
    logging.basicConfig()
    logging.getLogger().setLevel(logging.INFO if debug else logging.WARNING)
    logging.getLogger("refund_agent").setLevel(logging.DEBUG if debug else logging.WARNING)
    os.environ["FASTMCP_LOG_LEVEL"] = "INFO" if debug else "WARNING"


def exit_code(outcome: RunOutcome) -> int:
    if outcome.error == "invalid_input":
        return 2
    return 1 if outcome.error else 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    setup_logging(args.debug)
    db_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    console = Console()
    try:
        outcome = asyncio.run(run_request(args.message, args.email, args.variant, db_url))
    except Exception as exc:
        if args.debug:
            traceback.print_exc()
        name = type(exc).__name__
        console.print(escape(f"Error: unexpected {name}, run with --debug for details"))
        return 1
    print_outcome(console, outcome)
    return exit_code(outcome)


if __name__ == "__main__":
    raise SystemExit(main())
