import pytest
from pydantic import ValidationError

from refund_agent.models import Decision

EXAMPLE = {
    "items": [
        {"sku": "HP-200", "quantity": 1, "outcome": "refunded", "clauses": ["2.2"]},
        {"sku": "LMP-12", "quantity": 1, "outcome": "denied", "clauses": ["2.1"]},
    ],
    "clauses": [],
    "refund_ids": ["R-0003"],
    "customer_message": "I've refunded your headphones ($89.00). The desk lamp is past its "
    "30-day return window, so I can't refund it.",
}


def test_decision_accepts_plan_example():
    decision = Decision.model_validate(EXAMPLE)
    assert decision.items[0].outcome == "refunded"
    assert decision.refund_ids == ["R-0003"]


def test_decision_rejects_unknown_outcome():
    bad = {**EXAMPLE, "items": [{**EXAMPLE["items"][0], "outcome": "approved"}]}
    with pytest.raises(ValidationError):
        Decision.model_validate(bad)
