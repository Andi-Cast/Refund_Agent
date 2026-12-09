import psycopg

from refund_agent.context import RequestContext
from refund_agent.db import today

ORDER_QUERY = """
    SELECT order_id, delivered_on
    FROM orders
    WHERE order_id = %s AND lower(email) = lower(%s)
"""

LINE_QUERY = """
    SELECT l.sku, l.name, l.category, l.unit_price, l.quantity, l.final_sale,
           l.quantity - COALESCE(SUM(ri.quantity), 0) AS remaining
    FROM order_lines l
    LEFT JOIN refund_items ri ON ri.order_id = l.order_id AND ri.sku = l.sku
    WHERE l.order_id = %s
    GROUP BY l.order_id, l.sku
    ORDER BY l.sku
"""


def get_order(conn: psycopg.Connection, ctx: RequestContext, order_id: str) -> dict:
    with conn.transaction():
        order = conn.execute(ORDER_QUERY, (order_id, ctx.email)).fetchone()
        if order is None:
            return {"status": "not_found", "order_id": order_id}

        now = today(conn)
        lines = conn.execute(LINE_QUERY, (order_id,)).fetchall()

    days_since_delivery = (now - order["delivered_on"]).days

    items = [
        {
            "sku": line["sku"],
            "name": line["name"],
            "category": line["category"],
            "unit_price": f"{line['unit_price']:.2f}",
            "quantity": line["quantity"],
            "remaining": line["remaining"],
            "final_sale": line["final_sale"],
        }
        for line in lines
    ]

    return {
        "status": "ok",
        "order": {
            "order_id": order["order_id"],
            "delivered_on": order["delivered_on"].isoformat(),
            "today": now.isoformat(),
            "days_since_delivery": days_since_delivery,
            "items": items,
        },
    }


LIST_QUERY = """
    SELECT o.order_id, o.delivered_on, array_agg(l.name ORDER BY l.sku) AS items
    FROM orders o
    JOIN order_lines l USING (order_id)
    WHERE lower(o.email) = lower(%s)
    GROUP BY o.order_id
    ORDER BY o.delivered_on DESC, o.order_id
"""


def list_orders(conn: psycopg.Connection, ctx: RequestContext) -> dict:
    with conn.transaction():
        orders = conn.execute(LIST_QUERY, (ctx.email,)).fetchall()
    return {
        "status": "ok",
        "orders": [
            {
                "order_id": order["order_id"],
                "delivered_on": order["delivered_on"].isoformat(),
                "items": order["items"],
            }
            for order in orders
        ],
    }
