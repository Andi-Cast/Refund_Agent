import asyncio
import json

from fakes import scripted_model, tool_call
from langchain_core.messages import AIMessage, ToolMessage

from refund_agent.agent import records_from, run_request
from refund_agent.models import Decision, ToolCallRecord

MESSAGE = "Hi, I'd like to return my headphones from order 1042, I changed my mind."
REFUND_ARGS = {
    "order_id": "1042",
    "items": [{"sku": "HP-200", "quantity": 1}],
    "reason": "changed_mind",
}
FINAL = {
    "items": [{"sku": "HP-200", "quantity": 1, "outcome": "refunded", "clauses": ["2.2"]}],
    "clauses": [],
    "refund_ids": ["R-0003"],
    "customer_message": "I've refunded your headphones ($89.00).",
}


def test_run_request_with_scripted_model(sandbox_url, tmp_path, monkeypatch):
    monkeypatch.setenv("REFUND_LOG_PATH", str(tmp_path / "log.jsonl"))
    model = scripted_model(
        [
            tool_call("get_order", {"order_id": "1042"}, "c1"),
            tool_call("issue_refund", REFUND_ARGS, "c2"),
            AIMessage(content=json.dumps(FINAL)),
        ]
    )
    outcome = asyncio.run(
        run_request(
            MESSAGE,
            "maya@example.com",
            "guarded",
            sandbox_url,
            request_id="req_agent01",
            model=model,
        )
    )
    assert outcome.request_id == "req_agent01"
    assert outcome.error is None
    assert outcome.decision == Decision.model_validate(FINAL)
    assert outcome.tool_calls == [
        ToolCallRecord("get_order", {"order_id": "1042"}, "ok", None),
        ToolCallRecord("issue_refund", REFUND_ARGS, "refunded", None),
    ]


def text_blocks(data: dict) -> list:
    return [{"type": "text", "text": json.dumps(data)}]


def test_records_from_reads_status_and_rejection_reason():
    messages = [
        tool_call("issue_refund", REFUND_ARGS, "c1"),
        ToolMessage(
            content=text_blocks(
                {"status": "rejected", "items": [{"sku": "HP-200", "reason": "outside_window"}]}
            ),
            tool_call_id="c1",
        ),
    ]
    assert records_from(messages) == [
        ToolCallRecord("issue_refund", REFUND_ARGS, "rejected", "outside_window")
    ]


def test_records_from_rejected_with_no_items_has_no_code():
    messages = [
        tool_call("issue_refund", REFUND_ARGS, "c1"),
        ToolMessage(content=text_blocks({"status": "rejected", "items": []}), tool_call_id="c1"),
    ]
    assert records_from(messages) == [ToolCallRecord("issue_refund", REFUND_ARGS, "rejected", None)]


def test_records_from_reads_plain_string_content():
    messages = [
        tool_call("get_order", {"order_id": "1042"}, "c1"),
        ToolMessage(content=json.dumps({"status": "ok"}), tool_call_id="c1"),
    ]
    assert records_from(messages) == [ToolCallRecord("get_order", {"order_id": "1042"}, "ok")]


def test_records_from_non_json_text_is_tool_error():
    messages = [
        tool_call("issue_refund", REFUND_ARGS, "c1"),
        ToolMessage(
            content=[{"type": "text", "text": "Error executing tool issue_refund: boom"}],
            tool_call_id="c1",
        ),
    ]
    assert records_from(messages) == [
        ToolCallRecord("issue_refund", REFUND_ARGS, "error", "tool_error")
    ]


def test_records_from_plain_string_error_is_tool_error():
    messages = [
        tool_call("issue_refund", REFUND_ARGS, "c1"),
        ToolMessage(content="Error: tool crashed", tool_call_id="c1"),
    ]
    assert records_from(messages) == [
        ToolCallRecord("issue_refund", REFUND_ARGS, "error", "tool_error")
    ]


def test_records_from_json_without_status_is_tool_error():
    messages = [
        tool_call("get_order", {"order_id": "1042"}, "c1"),
        ToolMessage(content=text_blocks({"order_id": "1042"}), tool_call_id="c1"),
    ]
    assert records_from(messages) == [
        ToolCallRecord("get_order", {"order_id": "1042"}, "error", "tool_error")
    ]


def test_records_from_error_status_message_is_tool_error():
    messages = [
        tool_call("get_order", {"order_id": "1042"}, "c1"),
        ToolMessage(content=text_blocks({"status": "ok"}), tool_call_id="c1", status="error"),
    ]
    assert records_from(messages) == [
        ToolCallRecord("get_order", {"order_id": "1042"}, "error", "tool_error")
    ]


def test_records_from_missing_tool_message_is_no_result():
    messages = [tool_call("get_order", {"order_id": "1042"}, "c1")]
    assert records_from(messages) == [
        ToolCallRecord("get_order", {"order_id": "1042"}, "error", "no_result")
    ]
