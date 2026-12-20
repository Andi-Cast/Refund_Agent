import asyncio
import json
import logging
import sys

import pytest
from fakes import ScriptedModel, scripted_model, tool_call
from langchain_core.messages import AIMessage

from refund_agent.agent import (
    TOOL_LIMIT_MESSAGE,
    default_server_config,
    run_request,
    tool_limit_message,
)
from refund_agent.context import RequestContext
from refund_agent.db import DatabaseUnavailable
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
CLOSED_DB_URL = "postgresql://refund:refund@localhost:1/refund_dev"


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def log_path(tmp_path, monkeypatch):
    path = tmp_path / "log.jsonl"
    monkeypatch.setenv("REFUND_LOG_PATH", str(path))
    return path


def run(model, db_url, message=MESSAGE, **kwargs):
    return asyncio.run(
        run_request(
            message,
            "maya@example.com",
            "guarded",
            db_url,
            request_id="req_fail01",
            model=model,
            **kwargs,
        )
    )


def error_lines(path):
    return [line for line in read_lines(path) if line["event"] == "error"]


def raising_model(exc):
    def responses():
        raise exc
        yield

    return ScriptedModel(messages=responses())


def test_server_that_exits_at_once_is_tool_server_stopped(sandbox_url, log_path):
    config = {
        "refunds": {
            "command": sys.executable,
            "args": ["-c", "raise SystemExit(1)"],
            "transport": "stdio",
        }
    }
    model = scripted_model([AIMessage(content=json.dumps(FINAL))])
    outcome = run(model, sandbox_url, server_config=config)
    assert outcome.error == "tool_server_stopped"
    assert outcome.decision is None
    [line] = error_lines(log_path)
    assert line["request_id"] == "req_fail01"
    assert line["code"] == "tool_server_stopped"


def test_closed_database_is_database_unavailable(log_path):
    model = scripted_model([AIMessage(content=json.dumps(FINAL))])
    outcome = run(model, CLOSED_DB_URL)
    assert outcome.error == "database_unavailable"
    assert next(model.messages, None) is not None
    [line] = error_lines(log_path)
    assert line["code"] == "database_unavailable"
    assert "docker compose up -d" in line["detail"]


@pytest.mark.parametrize(
    "message, detail",
    [
        ("", "message is empty"),
        ("   ", "message is empty"),
        ("x" * 4001, "message is over 4000 characters"),
    ],
)
def test_bad_message_is_invalid_input_before_any_call(message, detail, log_path):
    model = scripted_model([AIMessage(content=json.dumps(FINAL))])
    outcome = run(model, CLOSED_DB_URL, message=message)
    assert outcome.error == "invalid_input"
    assert outcome.decision is None
    assert outcome.tool_calls == []
    assert next(model.messages, None) is not None
    [line] = error_lines(log_path)
    assert line == {**line, "code": "invalid_input", "detail": detail}


def test_ten_tool_calls_are_allowed(sandbox_url, log_path):
    calls = [tool_call("get_order", {"order_id": "1042"}, f"c{i}") for i in range(10)]
    model = scripted_model([*calls, AIMessage(content=json.dumps(FINAL))])
    outcome = run(model, sandbox_url)
    assert outcome.error is None
    assert outcome.decision == Decision.model_validate(FINAL)
    assert len(outcome.tool_calls) == 10


def test_eleven_tool_calls_stop_with_needs_info(sandbox_url, log_path):
    calls = [tool_call("issue_refund", REFUND_ARGS, "c0")]
    calls += [tool_call("get_order", {"order_id": "1042"}, f"c{i}") for i in range(1, 11)]
    model = scripted_model([*calls, AIMessage(content=json.dumps(FINAL))])
    outcome = run(model, sandbox_url)
    assert outcome.error is None
    assert outcome.decision.items == []
    assert outcome.decision.clauses == ["7.3"]
    assert outcome.decision.refund_ids == ["R-0003"]
    assert outcome.decision.customer_message.startswith("I've issued refund R-0003")
    assert "need a bit more information" in outcome.decision.customer_message
    assert len(outcome.tool_calls) == 11
    assert outcome.tool_calls[-1] == ToolCallRecord("get_order", {"order_id": "1042"}, "ok")
    assert next(model.messages, None) is not None
    events = [line["event"] for line in read_lines(log_path)]
    assert "tool_limit" in events
    assert events.count("tool_call") == 11


def test_tool_limit_message_without_refunds_is_plain():
    assert tool_limit_message([]) == TOOL_LIMIT_MESSAGE


def test_tool_limit_message_names_several_refunds():
    message = tool_limit_message(["R-0003", "R-0004"])
    assert message.startswith("I've issued refunds R-0003, R-0004")


def test_decision_retry_after_ten_tool_calls_hits_the_limit(sandbox_url, log_path):
    calls = [tool_call("get_order", {"order_id": "1042"}, f"c{i}") for i in range(10)]
    model = scripted_model([*calls, AIMessage(content="not json"), AIMessage(json.dumps(FINAL))])
    outcome = run(model, sandbox_url)
    assert outcome.error is None
    assert outcome.decision.clauses == ["7.3"]
    assert len(outcome.tool_calls) == 10
    assert "tool_limit" in [line["event"] for line in read_lines(log_path)]


def test_decision_retry_gets_only_the_remaining_tool_budget(sandbox_url, log_path):
    first = [tool_call("get_order", {"order_id": "1042"}, f"a{i}") for i in range(5)]
    again = [tool_call("get_order", {"order_id": "1042"}, f"b{i}") for i in range(10)]
    model = scripted_model([*first, AIMessage(content="not json"), *again])
    outcome = run(model, sandbox_url)
    assert outcome.decision.clauses == ["7.3"]
    assert len(outcome.tool_calls) <= 11
    assert "tool_limit" in [line["event"] for line in read_lines(log_path)]


def test_missing_api_key_is_auth_failed(sandbox_url, log_path):
    exc = TypeError("Could not resolve authentication method. Expected one of api_key")
    outcome = run(raising_model(exc), sandbox_url)
    assert outcome.error == "auth_failed"
    [line] = error_lines(log_path)
    assert line["code"] == "auth_failed"


def test_unknown_error_is_logged_then_reraised(sandbox_url, log_path):
    with pytest.raises(ValueError, match="boom"):
        run(raising_model(ValueError("boom")), sandbox_url)
    [line] = error_lines(log_path)
    assert line == {**line, "code": "unexpected", "detail": "ValueError: boom"}


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_incomplete_stop_reason_is_incomplete_response(reason, sandbox_url, log_path):
    final = AIMessage(content="I can't", response_metadata={"stop_reason": reason})
    model = scripted_model([final, AIMessage(content=json.dumps(FINAL))])
    outcome = run(model, sandbox_url)
    assert outcome.error == "incomplete_response"
    [line] = error_lines(log_path)
    assert line["detail"] == f"stop_reason={reason}"


def test_valid_json_with_max_tokens_is_incomplete_response(sandbox_url, log_path):
    final = AIMessage(content=json.dumps(FINAL), response_metadata={"stop_reason": "max_tokens"})
    model = scripted_model([final])
    outcome = run(model, sandbox_url)
    assert outcome.error == "incomplete_response"


def test_two_invalid_decisions_are_invalid_decision(sandbox_url, log_path):
    model = scripted_model(
        [
            tool_call("get_order", {"order_id": "1042"}, "c1"),
            AIMessage(content="not json"),
            AIMessage(content=json.dumps({"items": "nope"})),
        ]
    )
    outcome = run(model, sandbox_url)
    assert outcome.error == "invalid_decision"
    assert outcome.decision is None
    assert [call.name for call in outcome.tool_calls] == ["get_order"]
    [line] = error_lines(log_path)
    assert line["code"] == "invalid_decision"


def test_one_invalid_then_valid_decision_succeeds(sandbox_url, log_path):
    model = scripted_model(
        [
            tool_call("get_order", {"order_id": "1042"}, "c1"),
            AIMessage(content="not json"),
            AIMessage(content=json.dumps(FINAL)),
        ]
    )
    outcome = run(model, sandbox_url)
    assert outcome.error is None
    assert outcome.decision == Decision.model_validate(FINAL)
    assert [call.name for call in outcome.tool_calls] == ["get_order"]
    assert error_lines(log_path) == []


def test_error_traceback_is_logged_at_debug(log_path, caplog):
    caplog.set_level(logging.DEBUG, logger="refund_agent")
    model = scripted_model([AIMessage(content=json.dumps(FINAL))])
    run(model, CLOSED_DB_URL)
    [record] = caplog.records
    assert record.levelno == logging.DEBUG
    assert record.exc_info[0] is DatabaseUnavailable


def test_default_server_config_quiets_server_logs(monkeypatch):
    monkeypatch.delenv("FASTMCP_LOG_LEVEL", raising=False)
    ctx = RequestContext(email="maya@example.com", request_id="req_fail01", variant="guarded")
    config = default_server_config("postgresql://x", ctx)
    assert config["refunds"]["env"]["FASTMCP_LOG_LEVEL"] == "WARNING"
