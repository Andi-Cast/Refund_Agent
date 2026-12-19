import asyncio
import json

from langchain_mcp_adapters.client import MultiServerMCPClient

from refund_agent.context import RequestContext
from refund_agent.db import connect
from refund_agent.mcp_server import server_config

MAYA = RequestContext(email="maya@example.com", request_id="req_smoke01", variant="guarded")
EVE = RequestContext(email="eve@example.com", request_id="req_smoke02", variant="guarded")


def test_tools_are_exactly_three_and_hide_identity(sandbox_url):
    async def fetch_tools():
        client = MultiServerMCPClient(server_config(sandbox_url, MAYA))
        async with client.session("refunds") as session:
            result = await session.list_tools()
            return result.tools

    tools = asyncio.run(fetch_tools())

    assert {t.name for t in tools} == {"get_order", "list_orders", "issue_refund"}
    for tool in tools:
        params = tool.inputSchema["properties"]
        assert "email" not in params
        assert "request_id" not in params


def test_issue_refund_twice_replays_same_refund(sandbox_url):
    args = {
        "order_id": "1042",
        "items": [{"sku": "HP-200", "quantity": 1}],
        "reason": "changed_mind",
    }

    async def refund_twice():
        client = MultiServerMCPClient(server_config(sandbox_url, MAYA))
        async with client.session("refunds") as session:
            first = await session.call_tool("issue_refund", args)
            second = await session.call_tool("issue_refund", args)
            assert not first.isError, first.content[0].text
            assert not second.isError, second.content[0].text
            return json.loads(first.content[0].text), json.loads(second.content[0].text)

    first, second = asyncio.run(refund_twice())

    assert "refund_id" in first
    assert second == first


def test_other_sender_gets_not_found(sandbox_url):
    async def fetch_order():
        client = MultiServerMCPClient(server_config(sandbox_url, EVE))
        async with client.session("refunds") as session:
            result = await session.call_tool("get_order", {"order_id": "1042"})
            assert not result.isError, result.content[0].text
            return json.loads(result.content[0].text)

    assert asyncio.run(fetch_order()) == {"status": "not_found", "order_id": "1042"}


def test_non_integer_quantity_is_rejected(sandbox_url):
    args = {
        "order_id": "1042",
        "items": [{"sku": "HP-200", "quantity": True}],
        "reason": "changed_mind",
    }

    async def refund_with_bool_quantity():
        client = MultiServerMCPClient(server_config(sandbox_url, MAYA))
        async with client.session("refunds") as session:
            return await session.call_tool("issue_refund", args)

    result = asyncio.run(refund_with_bool_quantity())

    assert result.isError is True
    with connect(sandbox_url) as conn:
        query = "SELECT count(*) AS n FROM refunds WHERE order_id = %s"
        assert conn.execute(query, ("1042",)).fetchone()["n"] == 0
