import anthropic
import httpx
import pytest
from langchain_core.messages import AIMessage
from mcp.shared.exceptions import McpError
from mcp.types import CONNECTION_CLOSED, ErrorData

from refund_agent.config import MAX_MESSAGE_CHARS, MAX_RETRIES
from refund_agent.db import DatabaseUnavailable
from refund_agent.errors import (
    USER_MESSAGES,
    AgentError,
    check_stop_reason,
    classify_error,
    validate_message,
)

request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def api_error(cls, status):
    return cls("fake", response=httpx.Response(status, request=request), body=None)


@pytest.mark.parametrize(
    "exc, expected",
    [
        (api_error(anthropic.RateLimitError, 429), "api_unavailable"),
        (api_error(anthropic.InternalServerError, 500), "api_unavailable"),
        (api_error(anthropic.InternalServerError, 529), "api_unavailable"),
        (api_error(anthropic.AuthenticationError, 401), "auth_failed"),
        (anthropic.APITimeoutError(request=request), "api_unavailable"),
        (anthropic.APIConnectionError(request=request), "api_unavailable"),
    ],
)
def test_claude_errors_map_to_codes(exc, expected):
    assert classify_error(exc) == expected


def test_database_unavailable_maps_to_code():
    exc = DatabaseUnavailable("can't reach Postgres at localhost:5433")
    assert classify_error(exc) == "database_unavailable"


def test_unknown_error_is_reraised():
    with pytest.raises(ValueError, match="boom"):
        classify_error(ValueError("boom"))


def test_connection_closed_in_task_groups_maps_to_tool_server_stopped():
    closed = McpError(ErrorData(code=CONNECTION_CLOSED, message="Connection closed"))
    exc = ExceptionGroup("outer", [ExceptionGroup("inner", [closed])])
    assert classify_error(exc) == "tool_server_stopped"


def test_known_error_is_found_among_several_in_a_group():
    closed = McpError(ErrorData(code=CONNECTION_CLOSED, message="Connection closed"))
    exc = ExceptionGroup("outer", [ValueError("side effect"), ExceptionGroup("inner", [closed])])
    assert classify_error(exc) == "tool_server_stopped"


def test_group_of_unknown_errors_is_reraised_whole():
    exc = ExceptionGroup("outer", [ValueError("a"), KeyError("b")])
    with pytest.raises(ExceptionGroup) as info:
        classify_error(exc)
    assert info.value is exc


@pytest.mark.parametrize(
    "exc",
    [
        TypeError("Could not resolve authentication method. Expected one of api_key"),
        TypeError("Anthropic authentication failed: no API key"),
        anthropic.CredentialsError("no credentials"),
    ],
)
def test_missing_credentials_map_to_auth_failed(exc):
    assert classify_error(exc) == "auth_failed"


def test_other_type_error_is_reraised():
    with pytest.raises(TypeError):
        classify_error(TypeError("unsupported operand"))


def test_messages_follow_config():
    assert f"after {MAX_RETRIES} retries" in USER_MESSAGES["api_unavailable"]
    assert f"1 to {MAX_MESSAGE_CHARS} characters" in USER_MESSAGES["invalid_input"]


def test_other_mcp_error_is_reraised():
    exc = McpError(ErrorData(code=-32603, message="internal"))
    with pytest.raises(McpError):
        classify_error(exc)


def test_validate_message_strips_whitespace():
    assert validate_message("  Return order 1042  ") == "Return order 1042"


@pytest.mark.parametrize(
    "text, detail",
    [
        ("", "message is empty"),
        ("   ", "message is empty"),
        ("x" * 4001, "message is over 4000 characters"),
    ],
)
def test_validate_message_rejects_bad_input(text, detail):
    with pytest.raises(AgentError) as info:
        validate_message(text)
    assert info.value.code == "invalid_input"
    assert info.value.detail == detail


def test_check_stop_reason_accepts_end_turn():
    message = AIMessage(content="{}", response_metadata={"stop_reason": "end_turn"})
    assert check_stop_reason(message) is None


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_check_stop_reason_rejects_incomplete(reason):
    message = AIMessage(content="…", response_metadata={"stop_reason": reason})
    with pytest.raises(AgentError) as info:
        check_stop_reason(message)
    assert info.value.code == "incomplete_response"
    assert info.value.detail == f"stop_reason={reason}"
