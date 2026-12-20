import anthropic
from langchain_core.messages import AIMessage
from langgraph.errors import GraphRecursionError
from mcp.shared.exceptions import McpError
from mcp.types import CONNECTION_CLOSED

from refund_agent.config import MAX_MESSAGE_CHARS, MAX_RETRIES
from refund_agent.db import DatabaseUnavailable
from refund_agent.models import ErrorCode


class AgentError(Exception):
    def __init__(self, code: ErrorCode, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


USER_MESSAGES: dict[ErrorCode, str] = {
    "database_unavailable": "Error: can't reach Postgres. Run: docker compose up -d",
    "auth_failed": "Error: ANTHROPIC_API_KEY is missing or invalid",
    "api_unavailable": (
        f"Error: Claude API unavailable after {MAX_RETRIES} retries, try again later"
    ),
    "tool_server_stopped": "Error: the refund tool server stopped unexpectedly, try again",
    "invalid_decision": "Error: the agent gave an answer in the wrong shape, try again",
    "needs_info": "Error: the agent needs more information to finish this request",
    "incomplete_response": "Error: Claude stopped before finishing the answer, try again",
    "invalid_input": f"Error: the message must be 1 to {MAX_MESSAGE_CHARS} characters",
}


def known_code(exc: BaseException) -> ErrorCode | None:
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.CredentialsError)):
        return "auth_failed"
    elif isinstance(exc, TypeError) and "authentication" in str(exc):
        return "auth_failed"
    elif isinstance(
        exc,
        (
            anthropic.RateLimitError,
            anthropic.InternalServerError,
            anthropic.APIConnectionError,
            anthropic.APITimeoutError,
        ),
    ):
        return "api_unavailable"
    elif isinstance(exc, DatabaseUnavailable):
        return "database_unavailable"
    elif isinstance(exc, McpError) and exc.error.code == CONNECTION_CLOSED:
        return "tool_server_stopped"
    return None


def is_known(exc: BaseException) -> bool:
    return isinstance(exc, (GraphRecursionError, AgentError)) or known_code(exc) is not None


def unwrap(exc: BaseException) -> BaseException:
    if not isinstance(exc, BaseExceptionGroup):
        return exc
    leaves = [unwrap(inner) for inner in exc.exceptions]
    known = [leaf for leaf in leaves if is_known(leaf)]
    if known:
        return known[0]
    return leaves[0] if len(leaves) == 1 else exc


def classify_error(exc: BaseException) -> ErrorCode:
    exc = unwrap(exc)
    code = known_code(exc)
    if code is None:
        raise exc
    return code


def validate_message(text: str) -> str:
    text = text.strip()
    if not text:
        raise AgentError("invalid_input", "message is empty")
    if len(text) > MAX_MESSAGE_CHARS:
        raise AgentError("invalid_input", f"message is over {MAX_MESSAGE_CHARS} characters")
    return text


def check_stop_reason(message: AIMessage) -> None:
    reason = message.response_metadata.get("stop_reason")
    if reason in ("refusal", "max_tokens"):
        raise AgentError("incomplete_response", f"stop_reason={reason}")
