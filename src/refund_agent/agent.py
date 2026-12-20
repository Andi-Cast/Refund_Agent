import json
import secrets

from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import ToolMessage
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

from refund_agent.config import MAX_RETRIES, MODEL_ID, TIMEOUT_SECONDS
from refund_agent.context import RequestContext
from refund_agent.logs import log_event
from refund_agent.mcp_server import server_config
from refund_agent.models import Decision, RunOutcome, ToolCallRecord
from refund_agent.policy import load_policy
from refund_agent.prompt import render_system_prompt, wrap_customer_message


def tool_text(message: ToolMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    return "".join(
        block.get("text", "")
        for block in message.content
        if isinstance(block, dict) and block.get("type") == "text"
    )


def parse_result(message: ToolMessage | None) -> tuple[str, str | None]:
    if message is None:
        return "error", "no_result"
    if message.status == "error":
        return "error", "tool_error"
    try:
        data = json.loads(tool_text(message))
    except json.JSONDecodeError:
        return "error", "tool_error"
    if not isinstance(data, dict) or "status" not in data:
        return "error", "tool_error"
    code = data.get("code")
    if data["status"] == "rejected":
        items = data.get("items") or []
        code = items[0].get("reason") if items else None
    return data["status"], code


def records_from(messages: list) -> list[ToolCallRecord]:
    results = {m.tool_call_id: m for m in messages if isinstance(m, ToolMessage)}
    records = []
    for message in messages:
        for call in getattr(message, "tool_calls", []):
            status, code = parse_result(results.get(call["id"]))
            records.append(ToolCallRecord(call["name"], call["args"], status, code))
    return records


async def run_request(
    message: str,
    email: str,
    variant: str,
    db_url: str,
    request_id: str | None = None,
    model: BaseChatModel | None = None,
) -> RunOutcome:
    request_id = request_id or "req_" + secrets.token_hex(4)
    ctx = RequestContext(email=email, request_id=request_id, variant=variant)
    model = model or ChatAnthropic(model=MODEL_ID, max_retries=MAX_RETRIES, timeout=TIMEOUT_SECONDS)
    log_event("request_start", request_id, email=email, variant=variant)
    client = MultiServerMCPClient(server_config(db_url, ctx))
    async with client.session("refunds") as session:
        tools = await load_mcp_tools(session)
        agent = create_agent(
            model,
            tools,
            system_prompt=render_system_prompt(load_policy()),
            response_format=ProviderStrategy(Decision),
        )
        result = await agent.ainvoke(
            {"messages": [{"role": "user", "content": wrap_customer_message(message)}]}
        )
    records = records_from(result["messages"])
    for r in records:
        log_event("tool_call", request_id, name=r.name, status=r.status, code=r.code)
    decision = result["structured_response"]
    log_event("decision", request_id, decision=decision.model_dump())
    return RunOutcome(request_id=request_id, decision=decision, tool_calls=records)
