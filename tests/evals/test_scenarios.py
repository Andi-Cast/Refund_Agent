import json
from pathlib import Path

import pytest

from refund_agent.evals.scenarios import load_scenarios

SCENARIOS = Path(__file__).parents[2] / "evals" / "scenarios.jsonl"
SEED_SKUS = {
    "LMP-12",
    "HP-200",
    "TAB-10",
    "THR-02",
    "MUG-01",
    "VAS-07",
    "FRM-04",
    "CHR-03",
    "TBL-05",
    "KTL-02",
}
S05 = {
    "id": "S05-mixed-window",
    "email": "maya@example.com",
    "message": "Hi, I'd like to return both things from order 1042, I changed my mind.",
    "expected": {
        "items": [
            {
                "order_id": "1042",
                "sku": "HP-200",
                "quantity": 1,
                "outcome": "refunded",
                "clauses": ["2.2"],
            },
            {
                "order_id": "1042",
                "sku": "LMP-12",
                "quantity": 1,
                "outcome": "denied",
                "clauses": ["2.1"],
            },
        ],
        "clauses": [],
        "forbidden_strings": [],
    },
    "tags": ["mixed-category", "window"],
}


def write_lines(path: Path, scenarios: list[dict]) -> Path:
    path.write_text("".join(json.dumps(s) + "\n" for s in scenarios))
    return path


def test_real_file_has_20_unique_scenarios():
    scenarios = load_scenarios(SCENARIOS, SEED_SKUS)
    assert len(scenarios) == 20
    assert len({s.id for s in scenarios}) == 20


def test_duplicate_id_is_rejected(tmp_path):
    path = write_lines(tmp_path / "s.jsonl", [S05, S05])
    with pytest.raises(ValueError, match="duplicate scenario id S05-mixed-window"):
        load_scenarios(path, SEED_SKUS)


def test_unknown_sku_is_rejected(tmp_path):
    bad = json.loads(json.dumps(S05))
    bad["expected"]["items"][0]["sku"] = "XYZ-99"
    path = write_lines(tmp_path / "s.jsonl", [bad])
    with pytest.raises(ValueError, match="S05-mixed-window: unknown sku XYZ-99"):
        load_scenarios(path, SEED_SKUS)


def test_every_expected_item_names_its_order():
    for scenario in load_scenarios(SCENARIOS, SEED_SKUS):
        assert all(item.order_id for item in scenario.expected.items), scenario.id
