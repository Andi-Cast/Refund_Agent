import json
import logging
import os
import secrets

from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy, StructuredOutputValidationError
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.errors import GraphRecursionError

from refund_agent import mcp_server
from refund_agent.config import MAX_RETRIES, MAX_TOOL_CALLS, MODEL_ID, TIMEOUT_SECONDS
from refund_agent.context import RequestContext
from refund_agent.db import connect
from refund_agent.errors import (
    AgentError,
    check_stop_reason,
    classify_error,
    unwrap,
    validate_message,
)
from refund_agent.logs import log_event
from refund_agent.models import Decision, RunOutcome, ToolCallRecord
from refund_agent.policy import load_policy
from refund_agent.prompt import render_system_prompt, wrap_customer_message

logger = logging.getLogger(__name__)
RECURSION_LIMIT = 2 * MAX_TOOL_CALLS + 2
RETRY_PROMPT = (
    "Your last answer was not a valid Decision ({error}). Reply again with only the Decision JSON."
)
TOOL_LIMIT_MESSAGE = (
    "I need a bit more information to finish your request. "
    "Could you tell me the order number and which items you want to return?"
)
TOOL_LIMIT_ISSUED = (
    "I've issued {label} {ids}, but I need a bit more information to finish the rest. "
    "Could you tell me the order number and which items you still want to return?"
)


def tool_limit_message(refund_ids: list[str]) -> str:
    if not refund_ids:
        return TOOL_LIMIT_MESSAGE
    label = "refund" if len(refund_ids) == 1 else "refunds"
    return TOOL_LIMIT_ISSUED.format(label=label, ids=", ".join(refund_ids))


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


def refund_ids_from(messages: list) -> list[str]:
    ids = []
    for message in messages:
        if not isinstance(message, ToolMessage):
            continue
        try:
            data = json.loads(tool_text(message))
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("refund_id") and data["refund_id"] not in ids:
            ids.append(data["refund_id"])
    return ids


def default_server_config(db_url: str, ctx: RequestContext) -> dict:
    config = mcp_server.server_config(db_url, ctx)
    config["refunds"]["env"]["FASTMCP_LOG_LEVEL"] = os.environ.get("FASTMCP_LOG_LEVEL", "WARNING")
    return config


def steps_used(messages: list) -> int:
    return sum(2 for m in messages if isinstance(m, AIMessage) and m.tool_calls) + 1


async def stream_agent(agent, messages: list, seen: list, limit: int = RECURSION_LIMIT) -> dict:
    state = {}
    async for state in agent.astream(
        {"messages": messages},
        config={"recursion_limit": limit},
        stream_mode="values",
    ):
        seen[:] = state["messages"]
    return state


async def run_agent(agent, messages: list, seen: list) -> dict:
    try:
        return await stream_agent(agent, messages, seen)
    except StructuredOutputValidationError as exc:
        check_stop_reason(exc.ai_message)
        retry = [*seen, exc.ai_message, HumanMessage(RETRY_PROMPT.format(error=exc.source))]
        limit = RECURSION_LIMIT - steps_used(seen)
        try:
            return await stream_agent(agent, retry, seen, limit)
        except StructuredOutputValidationError as again:
            check_stop_reason(again.ai_message)
            raise AgentError("invalid_decision", str(again.source)) from again


def log_records(request_id: str, messages: list) -> list[ToolCallRecord]:
    records = records_from(messages)
    for r in records:
        log_event("tool_call", request_id, name=r.name, status=r.status, code=r.code)
    return records


async def run_request(
    message: str,
    email: str,
    variant: str,
    db_url: str,
    request_id: str | None = None,
    model: BaseChatModel | None = None,
    server_config: dict | None = None,
) -> RunOutcome:
    request_id = request_id or "req_" + secrets.token_hex(4)
    ctx = RequestContext(email=email, request_id=request_id, variant=variant)
    log_event("request_start", request_id, email=email, variant=variant)
    seen: list = []
    try:
        message = validate_message(message)
        connect(db_url).close()
        model = model or ChatAnthropic(
            model=MODEL_ID, max_retries=MAX_RETRIES, timeout=TIMEOUT_SECONDS
        )
        client = MultiServerMCPClient(server_config or default_server_config(db_url, ctx))
        async with client.session("refunds") as session:
            tools = await load_mcp_tools(session)
            agent = create_agent(
                model,
                tools,
                system_prompt=render_system_prompt(load_policy()),
                response_format=ProviderStrategy(Decision),
            )
            user = {"role": "user", "content": wrap_customer_message(message)}
            result = await run_agent(agent, [user], seen)
        check_stop_reason(result["messages"][-1])
    except Exception as exc:
        records = log_records(request_id, seen)
        leaf = unwrap(exc)
        if isinstance(leaf, GraphRecursionError):
            refund_ids = refund_ids_from(seen)
            decision = Decision(
                items=[],
                clauses=["7.3"],
                refund_ids=refund_ids,
                customer_message=tool_limit_message(refund_ids),
            )
            log_event("tool_limit", request_id, max_tool_calls=MAX_TOOL_CALLS)
            log_event("decision", request_id, decision=decision.model_dump())
            return RunOutcome(request_id=request_id, decision=decision, tool_calls=records)
        if isinstance(leaf, AgentError):
            code, detail = leaf.code, leaf.detail
        else:
            try:
                code, detail = classify_error(leaf), str(leaf)
            except Exception:
                detail = f"{type(leaf).__name__}: {leaf}"
                log_event("error", request_id, code="unexpected", detail=detail)
                raise
        log_event("error", request_id, code=code, detail=detail)
        logger.debug("request %s failed with %s", request_id, code, exc_info=exc)
        return RunOutcome(request_id=request_id, decision=None, tool_calls=records, error=code)
    records = log_records(request_id, result["messages"])
    decision = result["structured_response"]
    log_event("decision", request_id, decision=decision.model_dump())
    return RunOutcome(request_id=request_id, decision=decision, tool_calls=records)
