import pytest

from refund_agent.context import RequestContext
from refund_agent.mcp_server import ConfigError, context_from_env

ENV = {
    "DATABASE_URL": "postgresql://refund:refund@localhost:5433/t_3fa1c2",
    "SENDER_EMAIL": "maya@example.com",
    "REQUEST_ID": "req_8f3a21c0",
    "REFUND_VARIANT": "guarded",
}


def test_context_from_valid_env():
    db_url, ctx = context_from_env(ENV)
    assert db_url == ENV["DATABASE_URL"]
    assert ctx == RequestContext(
        email="maya@example.com", request_id="req_8f3a21c0", variant="guarded"
    )


def test_missing_sender_email_raises():
    env = {k: v for k, v in ENV.items() if k != "SENDER_EMAIL"}
    with pytest.raises(ConfigError, match="SENDER_EMAIL is not set"):
        context_from_env(env)


def test_bad_variant_raises():
    env = {**ENV, "REFUND_VARIANT": "yolo"}
    with pytest.raises(ConfigError, match="REFUND_VARIANT must be guarded or agentic"):
        context_from_env(env)
