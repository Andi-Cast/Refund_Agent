import argparse
import asyncio
import os

from dotenv import load_dotenv
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from refund_agent.agent import run_request
from refund_agent.config import DEFAULT_DATABASE_URL
from refund_agent.mcp_server import VARIANTS
from refund_agent.models import RunOutcome


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="refund-agent", description="Ask the refund agent.")
    parser.add_argument("message")
    parser.add_argument("--email", required=True)
    parser.add_argument("--variant", choices=VARIANTS, default="guarded")
    return parser


def print_outcome(console: Console, outcome: RunOutcome) -> None:
    console.print(f"request [bold]{outcome.request_id}[/bold]")
    for call in outcome.tool_calls:
        code = f" ({call.code})" if call.code else ""
        console.print(escape(f"  {call.name} {call.args} → {call.status}{code}"))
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


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    args = build_parser().parse_args(argv)
    db_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    outcome = asyncio.run(run_request(args.message, args.email, args.variant, db_url))
    print_outcome(Console(), outcome)


if __name__ == "__main__":
    main()
