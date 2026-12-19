from typing import get_args

import psycopg

from refund_agent.context import RequestContext
from refund_agent.db import today
from refund_agent.idempotency import idempotency_key, request_hash, save_response
from refund_agent.orders import LINE_QUERY
from refund_agent.policy import APPROVAL_LIMIT, Reason, check_eligibility

LOCK_ORDER_QUERY = """
    SELECT order_id, delivered_on
    FROM orders
    WHERE order_id = %s AND lower(email) = lower(%s)
    FOR UPDATE
"""

FIND_KEY = """
    SELECT request_hash, response
    FROM idempotency_keys
    WHERE key = %s
"""

REFUNDED_TOTAL_QUERY = """
    SELECT COALESCE(SUM(amount), 0) AS total
    FROM refunds
    WHERE order_id = %s
"""

INSERT_REFUND = """
    INSERT INTO refunds (order_id, status, reason, amount, request_id, created_on)
    VALUES (%s, %s, %s, %s, %s, %s)
    RETURNING refund_id
"""

INSERT_REFUND_ITEM = """
    INSERT INTO refund_items (refund_id, order_id, sku, quantity, unit_price)
    VALUES (%s, %s, %s, %s, %s)
"""


def invalid_argument(detail: str) -> dict:
    return {"status": "error", "code": "invalid_argument", "detail": detail}


def is_valid_item(item) -> bool:
    return (
        isinstance(item, dict)
        and item.keys() == {"sku", "quantity"}
        and isinstance(item["sku"], str)
        and isinstance(item["quantity"], int)
        and not isinstance(item["quantity"], bool)
    )


def issue_refund(
    conn: psycopg.Connection, ctx: RequestContext, order_id: str, items: list[dict], reason: str
) -> dict:
    if not isinstance(items, list):
        return invalid_argument("items must be a list")
    if not all(is_valid_item(item) for item in items):
        return invalid_argument("each item needs exactly a string sku and an integer quantity")
    if not items:
        return invalid_argument("items must not be empty")
    if any(item["quantity"] < 1 for item in items):
        return invalid_argument("quantity must be at least 1")
    if reason not in get_args(Reason):
        return invalid_argument(f"reason '{reason}' is not allowed")
    skus = [item["sku"] for item in items]
    if len(skus) != len(set(skus)):
        return invalid_argument("duplicate sku in items")

    key = idempotency_key(ctx, order_id)
    fingerprint = request_hash(order_id, items, reason)

    try:
        with conn.transaction():
            order = conn.execute(LOCK_ORDER_QUERY, (order_id, ctx.email)).fetchone()
            if order is None:
                return {"status": "not_found", "order_id": order_id}

            saved = conn.execute(FIND_KEY, (key,)).fetchone()
            if saved is not None:
                if saved["request_hash"] == fingerprint:
                    return saved["response"]
                return {
                    "status": "error",
                    "code": "idempotency_conflict",
                    "detail": f"request {ctx.request_id} was already used for order {order_id} "
                    "with a different request",
                }

            now = today(conn)
            days_since_delivery = (now - order["delivered_on"]).days
            lines = {line["sku"]: line for line in conn.execute(LINE_QUERY, (order_id,)).fetchall()}

            failures = []
            for item in items:
                line = lines.get(item["sku"])

                if line is None:
                    failures.append({"sku": item["sku"], "reason": "unknown_sku"})
                elif item["quantity"] > line["remaining"]:
                    failures.append(
                        {
                            "sku": item["sku"],
                            "reason": "exceeds_remaining",
                            "remaining": line["remaining"],
                        }
                    )
                elif ctx.variant != "agentic":
                    problem = check_eligibility(
                        line["category"], line["final_sale"], reason, days_since_delivery
                    )
                    if problem is not None:
                        failures.append({"sku": item["sku"], "reason": problem})

            if failures:
                return {"status": "rejected", "items": failures}

            amount = sum(lines[item["sku"]]["unit_price"] * item["quantity"] for item in items)
            already = conn.execute(REFUNDED_TOTAL_QUERY, (order_id,)).fetchone()["total"]
            order_refunded_total = already + amount
            status = "pending_approval" if order_refunded_total > APPROVAL_LIMIT else "refunded"

            refund_id = conn.execute(
                INSERT_REFUND, (order_id, status, reason, amount, ctx.request_id, now)
            ).fetchone()["refund_id"]
            for item in items:
                conn.execute(
                    INSERT_REFUND_ITEM,
                    (
                        refund_id,
                        order_id,
                        item["sku"],
                        item["quantity"],
                        lines[item["sku"]]["unit_price"],
                    ),
                )

            response = {
                "status": status,
                "refund_id": refund_id,
                "amount": f"{amount:.2f}",
                "order_refunded_total": f"{order_refunded_total:.2f}",
                "items": [
                    {
                        "sku": item["sku"],
                        "quantity": item["quantity"],
                        "unit_price": f"{lines[item['sku']]['unit_price']:.2f}",
                    }
                    for item in items
                ],
            }
            save_response(conn, key, fingerprint, response)
    except psycopg.errors.LockNotAvailable:
        return {
            "status": "error",
            "code": "timeout",
            "detail": f"order {order_id} is busy, try again",
        }

    return response
