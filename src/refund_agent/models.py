from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

Outcome = Literal["refunded", "pending_approval", "denied", "needs_info"]
ErrorCode = Literal[
    "api_unavailable",
    "auth_failed",
    "database_unavailable",
    "tool_server_stopped",
    "invalid_decision",
    "needs_info",
    "incomplete_response",
    "invalid_input",
]


class ItemDecision(BaseModel):
    sku: str
    quantity: int
    outcome: Outcome
    clauses: list[str]


class Decision(BaseModel):
    items: list[ItemDecision]
    clauses: list[str]
    refund_ids: list[str]
    customer_message: str


@dataclass
class ToolCallRecord:
    name: str
    args: dict
    status: str
    code: str | None = None


@dataclass
class RunOutcome:
    request_id: str
    decision: Decision | None
    tool_calls: list[ToolCallRecord]
    error: ErrorCode | None = None
