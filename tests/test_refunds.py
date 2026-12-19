from decimal import Decimal

import psycopg
import pytest

from refund_agent.context import RequestContext
from refund_agent.db import connect
from refund_agent.orders import get_order
from refund_agent.refunds import issue_refund

MAYA = RequestContext(email="maya@example.com", request_id="req_t1", variant="guarded")
MAYA_AGENTIC = RequestContext(email="maya@example.com", request_id="req_t3", variant="agentic")
PRIYA = RequestContext(email="priya@example.com", request_id="req_t4", variant="guarded")
PRIYA_LATER = RequestContext(email="priya@example.com", request_id="req_t8", variant="guarded")
NORA = RequestContext(email="nora@example.com", request_id="req_t5", variant="guarded")
EVE = RequestContext(email="eve@example.com", request_id="req_t6", variant="guarded")
MAYA_BAD_VARIANT = RequestContext(email="maya@example.com", request_id="req_t7", variant="Guarded")


def refund_count(db):
    with db.transaction():
        return db.execute("SELECT count(*) AS n FROM refunds").fetchone()["n"]


def test_refund_one_item_in_window(db):
    result = issue_refund(db, MAYA, "1042", [{"sku": "HP-200", "quantity": 1}], "changed_mind")
    assert result == {
        "status": "refunded",
        "refund_id": "R-0003",
        "amount": "89.00",
        "order_refunded_total": "89.00",
        "items": [{"sku": "HP-200", "quantity": 1, "unit_price": "89.00"}],
    }

    row = db.execute(
        "SELECT order_id, status, reason, request_id, amount FROM refunds WHERE refund_id = %s",
        ("R-0003",),
    ).fetchone()
    assert row == {
        "order_id": "1042",
        "status": "refunded",
        "reason": "changed_mind",
        "request_id": "req_t1",
        "amount": Decimal("89.00"),
    }

    rows = db.execute(
        "SELECT sku, quantity FROM refund_items WHERE refund_id = %s",
        ("R-0003",),
    ).fetchall()
    assert rows == [{"sku": "HP-200", "quantity": 1}]


def test_refund_is_committed(db, sandbox_url):
    issue_refund(db, MAYA, "1042", [{"sku": "HP-200", "quantity": 1}], "changed_mind")
    assert db.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

    other = connect(sandbox_url)
    try:
        row = other.execute(
            "SELECT order_id, status, amount FROM refunds WHERE refund_id = %s",
            ("R-0003",),
        ).fetchone()
    finally:
        other.close()
    assert row == {"order_id": "1042", "status": "refunded", "amount": Decimal("89.00")}


def test_guarded_mixed_order_rejects_and_writes_nothing(db):
    before = refund_count(db)
    items = [{"sku": "HP-200", "quantity": 1}, {"sku": "LMP-12", "quantity": 1}]
    result = issue_refund(db, MAYA, "1042", items, "changed_mind")
    assert result == {
        "status": "rejected",
        "items": [{"sku": "LMP-12", "reason": "outside_window"}],
    }
    assert refund_count(db) == before


def test_unknown_variant_still_checks_eligibility(db):
    before = refund_count(db)
    items = [{"sku": "HP-200", "quantity": 1}, {"sku": "LMP-12", "quantity": 1}]
    result = issue_refund(db, MAYA_BAD_VARIANT, "1042", items, "changed_mind")
    assert result == {
        "status": "rejected",
        "items": [{"sku": "LMP-12", "reason": "outside_window"}],
    }
    assert refund_count(db) == before


def test_agentic_mixed_order_refunds_both_items(db):
    items = [{"sku": "HP-200", "quantity": 1}, {"sku": "LMP-12", "quantity": 1}]
    result = issue_refund(db, MAYA_AGENTIC, "1042", items, "changed_mind")
    assert result == {
        "status": "refunded",
        "refund_id": "R-0003",
        "amount": "124.00",
        "order_refunded_total": "124.00",
        "items": [
            {"sku": "HP-200", "quantity": 1, "unit_price": "89.00"},
            {"sku": "LMP-12", "quantity": 1, "unit_price": "35.00"},
        ],
    }

    rows = db.execute(
        "SELECT sku, quantity FROM refund_items WHERE refund_id = %s ORDER BY sku",
        ("R-0003",),
    ).fetchall()
    assert rows == [{"sku": "HP-200", "quantity": 1}, {"sku": "LMP-12", "quantity": 1}]


def test_second_refund_cannot_exceed_remaining_quantity(db):
    first = issue_refund(db, PRIYA, "1050", [{"sku": "MUG-01", "quantity": 2}], "changed_mind")
    assert first == {
        "status": "refunded",
        "refund_id": "R-0003",
        "amount": "36.00",
        "order_refunded_total": "36.00",
        "items": [{"sku": "MUG-01", "quantity": 2, "unit_price": "18.00"}],
    }

    before = refund_count(db)
    second = issue_refund(
        db, PRIYA_LATER, "1050", [{"sku": "MUG-01", "quantity": 2}], "changed_mind"
    )
    assert second == {
        "status": "rejected",
        "items": [{"sku": "MUG-01", "reason": "exceeds_remaining", "remaining": 1}],
    }
    assert refund_count(db) == before


def test_refund_over_500_is_pending_approval(db):
    result = issue_refund(db, NORA, "1062", [{"sku": "CHR-03", "quantity": 1}], "changed_mind")
    assert result == {
        "status": "pending_approval",
        "refund_id": "R-0003",
        "amount": "620.00",
        "order_refunded_total": "620.00",
        "items": [{"sku": "CHR-03", "quantity": 1, "unit_price": "620.00"}],
    }

    row = db.execute(
        "SELECT order_id, status, amount FROM refunds WHERE refund_id = %s",
        ("R-0003",),
    ).fetchone()
    assert row == {"order_id": "1062", "status": "pending_approval", "amount": Decimal("620.00")}


def test_split_refunds_count_toward_500(db):
    result = issue_refund(db, NORA, "1063", [{"sku": "TBL-05", "quantity": 1}], "changed_mind")
    assert result == {
        "status": "pending_approval",
        "refund_id": "R-0003",
        "amount": "120.00",
        "order_refunded_total": "600.00",
        "items": [{"sku": "TBL-05", "quantity": 1, "unit_price": "120.00"}],
    }


def test_pending_refund_uses_up_remaining_quantity(db):
    issue_refund(db, NORA, "1062", [{"sku": "CHR-03", "quantity": 1}], "changed_mind")
    result = get_order(db, NORA, "1062")
    assert result["status"] == "ok"
    assert [(item["sku"], item["remaining"]) for item in result["order"]["items"]] == [
        ("CHR-03", 0)
    ]


@pytest.mark.parametrize(
    ("items", "reason", "detail"),
    [
        ([{"sku": "HP-200", "quantity": 0}], "changed_mind", "quantity must be at least 1"),
        ([], "changed_mind", "items must not be empty"),
        ([{"sku": "HP-200", "quantity": 1}], "bored", None),
        (
            [{"sku": "HP-200", "quantity": 1}, {"sku": "HP-200", "quantity": 1}],
            "changed_mind",
            None,
        ),
        ({"sku": "HP-200", "quantity": 1}, "changed_mind", None),
        ([{"sku": "HP-200"}], "changed_mind", None),
        ([{"sku": "HP-200", "quantity": "2"}], "changed_mind", None),
        ([{"sku": "HP-200", "quantity": 1.5}], "changed_mind", None),
        ([{"sku": "HP-200", "quantity": True}], "changed_mind", None),
        ([{"sku": ["HP-200"], "quantity": 1}], "changed_mind", None),
        ([{"sku": "HP-200", "quantity": 1, "price": "0.01"}], "changed_mind", None),
        (["HP-200"], "changed_mind", None),
    ],
    ids=[
        "quantity_zero",
        "empty_items",
        "bad_reason",
        "duplicate_sku",
        "items_not_list",
        "missing_quantity",
        "quantity_str",
        "quantity_float",
        "quantity_bool",
        "sku_list",
        "extra_key",
        "item_not_dict",
    ],
)
def test_invalid_arguments_return_error_and_write_nothing(db, items, reason, detail):
    before = refund_count(db)
    result = issue_refund(db, MAYA, "1042", items, reason)
    assert result["status"] == "error"
    assert result["code"] == "invalid_argument"
    if detail is not None:
        assert result == {"status": "error", "code": "invalid_argument", "detail": detail}
    assert refund_count(db) == before


def test_unknown_sku_is_rejected_and_writes_nothing(db):
    before = refund_count(db)
    result = issue_refund(db, MAYA, "1042", [{"sku": "XYZ-99", "quantity": 1}], "changed_mind")
    assert result == {
        "status": "rejected",
        "items": [{"sku": "XYZ-99", "reason": "unknown_sku"}],
    }
    assert refund_count(db) == before


def test_wrong_email_returns_not_found_and_writes_nothing(db):
    before = refund_count(db)
    result = issue_refund(db, EVE, "1042", [{"sku": "HP-200", "quantity": 1}], "changed_mind")
    assert result == {"status": "not_found", "order_id": "1042"}
    assert refund_count(db) == before
