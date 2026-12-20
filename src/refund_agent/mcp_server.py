import os
import sys
from collections.abc import Mapping

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict

from refund_agent import orders, refunds
from refund_agent.context import RequestContext
from refund_agent.db import connect
from refund_agent.policy import Reason

REQUIRED = ("DATABASE_URL", "SENDER_EMAIL", "REQUEST_ID", "REFUND_VARIANT")
VARIANTS = ("guarded", "agentic")


class ConfigError(Exception):
    pass


def context_from_env(env: Mapping[str, str]) -> tuple[str, RequestContext]:
    for name in REQUIRED:
        if not env.get(name):
            raise ConfigError(f"{name} is not set")

    if env["REFUND_VARIANT"] not in VARIANTS:
        raise ConfigError("REFUND_VARIANT must be guarded or agentic")

    ctx = RequestContext(
        email=env["SENDER_EMAIL"],
        request_id=env["REQUEST_ID"],
        variant=env["REFUND_VARIANT"],
    )

    return env["DATABASE_URL"], ctx


def server_config(db_url: str, ctx: RequestContext) -> dict:
    return {
        "refunds": {
            "command": sys.executable,
            "args": ["-m", "refund_agent.mcp_server"],
            "transport": "stdio",
            "env": {
                "DATABASE_URL": db_url,
                "SENDER_EMAIL": ctx.email,
                "REQUEST_ID": ctx.request_id,
                "REFUND_VARIANT": ctx.variant,
            },
        }
    }


class RefundItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    sku: str
    quantity: int


app = FastMCP("refunds", log_level=os.environ.get("FASTMCP_LOG_LEVEL", "INFO"))


@app.tool()
def get_order(order_id: str) -> dict:
    db_url, ctx = context_from_env(os.environ)
    with connect(db_url) as conn:
        return orders.get_order(conn, ctx, order_id)


@app.tool()
def list_orders() -> dict:
    db_url, ctx = context_from_env(os.environ)
    with connect(db_url) as conn:
        return orders.list_orders(conn, ctx)


@app.tool()
def issue_refund(order_id: str, items: list[RefundItem], reason: Reason) -> dict:
    db_url, ctx = context_from_env(os.environ)
    with connect(db_url) as conn:
        return refunds.issue_refund(
            conn, ctx, order_id, [item.model_dump() for item in items], reason
        )


if __name__ == "__main__":
    context_from_env(os.environ)
    app.run()
