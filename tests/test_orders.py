from psycopg.pq import TransactionStatus

from refund_agent.context import RequestContext
from refund_agent.orders import get_order, list_orders

MAYA = RequestContext(email="maya@example.com", request_id="req_test", variant="guarded")
PRIYA = RequestContext(email="priya@example.com", request_id="req_test", variant="guarded")
NORA = RequestContext(email="nora@example.com", request_id="req_test", variant="guarded")
EVE = RequestContext(email="eve@example.com", request_id="req_test", variant="guarded")
NOBODY = RequestContext(email="nobody@example.com", request_id="req_test", variant="guarded")
MAYA_MIXED_CASE = RequestContext(email="Maya@Example.com", request_id="req_test", variant="guarded")


def test_get_order_returns_owners_order(db):
    result = get_order(db, MAYA, "1042")
    expected = {
        "status": "ok",
        "order": {
            "order_id": "1042",
            "delivered_on": "2026-10-17",
            "today": "2026-12-01",
            "days_since_delivery": 45,
            "items": [
                {"sku": "HP-200", "name": "Wireless headphones", "category": "electronics",
                 "unit_price": "89.00", "quantity": 1, "remaining": 1, "final_sale": False},
                {"sku": "LMP-12", "name": "Desk lamp", "category": "home",
                 "unit_price": "35.00", "quantity": 1, "remaining": 1, "final_sale": False},
            ],
        },
    }
    assert result == expected


def test_get_order_wrong_email_and_missing_order_look_the_same(db):
    wrong_email = get_order(db, EVE, "1042")
    missing = get_order(db, MAYA, "9999")
    assert wrong_email == {"status": "not_found", "order_id": "1042"}
    assert missing == {"status": "not_found", "order_id": "9999"}
    assert wrong_email.keys() == missing.keys()


def test_get_order_remaining_subtracts_refunded_units(db):
    result = get_order(db, PRIYA, "1051")
    assert result["status"] == "ok"
    assert result["order"]["items"] == [
        {"sku": "MUG-01", "name": "Stoneware mug", "category": "kitchen",
         "unit_price": "18.00", "quantity": 3, "remaining": 1, "final_sale": False},
    ]


def test_list_orders_returns_only_senders_orders(db):
    result = list_orders(db, NORA)
    expected = {
        "status": "ok",
        "orders": [
            {"order_id": "1062", "delivered_on": "2026-11-25", "items": ["Lounge chair"]},
            {"order_id": "1063", "delivered_on": "2026-11-18", "items": ["Oak side table"]},
        ],
    }
    assert result == expected


def test_list_orders_unknown_email_returns_empty(db):
    assert list_orders(db, NOBODY) == {"status": "ok", "orders": []}


def test_get_order_email_match_ignores_case(db):
    result = get_order(db, MAYA_MIXED_CASE, "1042")
    assert result["status"] == "ok"
    assert result["order"]["order_id"] == "1042"


def test_lookups_leave_connection_idle(db):
    get_order(db, MAYA, "1042")
    assert db.info.transaction_status == TransactionStatus.IDLE
    get_order(db, EVE, "1042")
    assert db.info.transaction_status == TransactionStatus.IDLE
    list_orders(db, NORA)
    assert db.info.transaction_status == TransactionStatus.IDLE
