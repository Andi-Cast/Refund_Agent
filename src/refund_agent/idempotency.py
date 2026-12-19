import hashlib
import json

import psycopg
from psycopg.types.json import Jsonb

from refund_agent.context import RequestContext
from refund_agent.db import today

INSERT_KEY = """
    INSERT INTO idempotency_keys (key, request_hash, response, created_on)
    VALUES (%s, %s, %s, %s)
"""


def request_hash(order_id: str, items: list[dict], reason: str) -> str:
    sorted_items = sorted([[item["sku"], item["quantity"]] for item in items])
    text = json.dumps(
        {"items": sorted_items, "order_id": order_id, "reason": reason},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(text.encode()).hexdigest()


def idempotency_key(ctx: RequestContext, order_id: str) -> str:
    return f"{ctx.request_id}:{order_id}"


def save_response(conn: psycopg.Connection, key: str, request_hash: str, response: dict) -> None:
    conn.execute(INSERT_KEY, (key, request_hash, Jsonb(response), today(conn)))
