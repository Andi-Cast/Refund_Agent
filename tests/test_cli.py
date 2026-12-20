import pytest
from rich.console import Console

from refund_agent import cli
from refund_agent.cli import build_parser, print_outcome
from refund_agent.errors import USER_MESSAGES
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


def test_print_outcome_with_error_shows_user_message():
    console = Console(record=True, width=120)
    outcome = RunOutcome(
        request_id="req_cli02",
        decision=None,
        tool_calls=[ToolCallRecord("get_order", {"order_id": "1042"}, "ok")],
        error="database_unavailable",
    )
    print_outcome(console, outcome)
    text = console.export_text()
    assert "req_cli02" in text
    assert "get_order {'order_id': '1042'} → ok" in text
    assert USER_MESSAGES["database_unavailable"] in text


@pytest.fixture(autouse=True)
def restore_env(monkeypatch):
    monkeypatch.setenv("FASTMCP_LOG_LEVEL", "WARNING")


def fake_run(outcome=None, exc=None):
    async def run_request(*args, **kwargs):
        if exc:
            raise exc
        return outcome

    return run_request


@pytest.mark.parametrize(
    "error, code",
    [(None, 0), ("database_unavailable", 1), ("api_unavailable", 1), ("invalid_input", 2)],
)
def test_main_exit_codes(error, code, monkeypatch, capsys):
    outcome = RunOutcome(request_id="req_cli03", decision=None, tool_calls=[], error=error)
    if error is None:
        outcome = OUTCOME
    monkeypatch.setattr(cli, "run_request", fake_run(outcome))
    assert cli.main(["Return order 1042", "--email", "maya@example.com"]) == code
    if error:
        assert USER_MESSAGES[error] in capsys.readouterr().out


def test_main_unexpected_error_has_no_traceback(monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_request", fake_run(exc=ValueError("boom")))
    assert cli.main(["hi", "--email", "maya@example.com"]) == 1
    captured = capsys.readouterr()
    assert "ValueError" in captured.out
    assert "Traceback" not in captured.out + captured.err


def test_main_debug_prints_traceback(monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_request", fake_run(exc=ValueError("boom")))
    assert cli.main(["hi", "--email", "maya@example.com", "--debug"]) == 1
    assert "Traceback" in capsys.readouterr().err
