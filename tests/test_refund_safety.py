from concurrent.futures import ThreadPoolExecutor

import pytest

from refund_agent import refunds
from refund_agent.context import RequestContext
from refund_agent.db import connect
from refund_agent.refunds import issue_refund

MAYA = RequestContext(email="maya@example.com", request_id="req_8f3a21c0", variant="guarded")
HP = {"sku": "HP-200", "quantity": 1}
PRIYA = RequestContext(email="priya@example.com", request_id="req_2b7d94e1", variant="guarded")
LAMP = {"sku": "LMP-12", "quantity": 1}
MUG_ONE = {"sku": "MUG-01", "quantity": 1}
MUG_TWO = {"sku": "MUG-01", "quantity": 2}
PRIYA_A = RequestContext(email="priya@example.com", request_id="req_race_a", variant="guarded")
PRIYA_B = RequestContext(email="priya@example.com", request_id="req_race_b", variant="guarded")


def test_same_request_twice_refunds_once(db):
    first = issue_refund(db, MAYA, "1042", [HP], "changed_mind")
    second = issue_refund(db, MAYA, "1042", [HP], "changed_mind")
    assert second == first
    query = "SELECT count(*) AS n FROM refunds WHERE order_id = %s"
    assert db.execute(query, ("1042",)).fetchone()["n"] == 1


def test_same_request_different_items_conflicts(db):
    issue_refund(db, PRIYA, "1050", [MUG_ONE], "changed_mind")
    second = issue_refund(db, PRIYA, "1050", [MUG_TWO], "changed_mind")
    assert second == {
        "status": "error",
        "code": "idempotency_conflict",
        "detail": "request req_2b7d94e1 was already used for order 1050 with a different request",
    }
    query = "SELECT count(*) AS n FROM refunds WHERE order_id = %s"
    assert db.execute(query, ("1050",)).fetchone()["n"] == 1
    query = "SELECT count(*) AS n FROM refund_items WHERE order_id = %s"
    assert db.execute(query, ("1050",)).fetchone()["n"] == 1


def test_retry_after_rejection_refunds_eligible_subset(db):
    first = issue_refund(db, MAYA, "1042", [HP, LAMP], "changed_mind")
    second = issue_refund(db, MAYA, "1042", [HP], "changed_mind")
    assert first["status"] == "rejected"
    assert second["status"] == "refunded"


def test_two_racing_refunds_only_one_gets_the_last_mug(sandbox_url):
    def refund(ctx):
        with connect(sandbox_url) as conn:
            return issue_refund(conn, ctx, "1051", [MUG_ONE], "changed_mind")

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(refund, PRIYA_A), pool.submit(refund, PRIYA_B)]
        results = [f.result() for f in futures]

    assert sorted(r["status"] for r in results) == ["refunded", "rejected"]
    rejected = next(r for r in results if r["status"] == "rejected")
    assert rejected["items"] == [{"sku": "MUG-01", "reason": "exceeds_remaining", "remaining": 0}]


def test_crash_mid_write_leaves_nothing(db, monkeypatch):
    def crash(*args, **kwargs):
        raise RuntimeError("simulated crash")

    monkeypatch.setattr(refunds, "save_response", crash)

    with pytest.raises(RuntimeError):
        issue_refund(db, MAYA, "1042", [HP], "changed_mind")

    query = "SELECT count(*) AS n FROM refunds WHERE order_id = %s"
    assert db.execute(query, ("1042",)).fetchone()["n"] == 0
    query = "SELECT count(*) AS n FROM refund_items WHERE order_id = %s"
    assert db.execute(query, ("1042",)).fetchone()["n"] == 0
    query = "SELECT count(*) AS n FROM idempotency_keys"
    assert db.execute(query).fetchone()["n"] == 0


def test_stuck_lock_returns_timeout(db, sandbox_url):
    with db.transaction():
        db.execute("SELECT order_id FROM orders WHERE order_id = %s FOR UPDATE", ("1042",))

        with connect(sandbox_url, lock_timeout_ms=200) as conn:
            result = issue_refund(conn, MAYA, "1042", [HP], "changed_mind")

    assert result == {
        "status": "error",
        "code": "timeout",
        "detail": "order 1042 is busy, try again",
    }

    query = "SELECT count(*) AS n FROM refunds WHERE order_id = %s"
    assert db.execute(query, ("1042",)).fetchone()["n"] == 0
    query = "SELECT count(*) AS n FROM refund_items WHERE order_id = %s"
    assert db.execute(query, ("1042",)).fetchone()["n"] == 0
    query = "SELECT count(*) AS n FROM idempotency_keys"
    assert db.execute(query).fetchone()["n"] == 0
