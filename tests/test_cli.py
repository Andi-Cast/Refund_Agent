import pytest
from rich.console import Console

from refund_agent.cli import build_parser, print_outcome
from refund_agent.models import Decision, RunOutcome, ToolCallRecord

OUTCOME = RunOutcome(
    request_id="req_cli01",
    decision=Decision(
        items=[
            {"sku": "HP-200", "quantity": 1, "outcome": "refunded", "clauses": ["2.2"]},
            {"sku": "[LMP-12]", "quantity": 1, "outcome": "denied", "clauses": ["[see 2.1]"]},
        ],
        clauses=[],
        refund_ids=["R-0003"],
        customer_message="I've refunded your headphones [$89.00].",
    ),
    tool_calls=[
        ToolCallRecord("get_order", {"order_id": "1042"}, "ok"),
        ToolCallRecord("issue_refund", {"order_id": "1042"}, "rejected", "outside_window"),
    ],
)


def test_parser_reads_message_email_and_default_variant():
    args = build_parser().parse_args(["Return order 1042", "--email", "maya@example.com"])
    assert args.message == "Return order 1042"
    assert args.email == "maya@example.com"
    assert args.variant == "guarded"


def test_parser_rejects_unknown_variant():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["hi", "--email", "maya@example.com", "--variant", "yolo"])


def test_print_outcome_shows_request_tools_table_and_message():
    console = Console(record=True, width=120)
    print_outcome(console, OUTCOME)
    text = console.export_text()
    assert "req_cli01" in text
    assert "issue_refund {'order_id': '1042'} → rejected (outside_window)" in text
    assert "[LMP-12]" in text and "denied" in text and "[see 2.1]" in text
    assert "refunds: R-0003" in text
    assert "I've refunded your headphones [$89.00]." in text
