import re

import pytest

from refund_agent.policy import (
    APPROVAL_LIMIT,
    DAMAGE_REPORT_DAYS,
    ELECTRONICS_WINDOW_DAYS,
    STANDARD_WINDOW_DAYS,
    check_eligibility,
    load_policy,
)


@pytest.mark.parametrize(
    "category, days, expected",
    [
        ("home", 30, None),
        ("home", 31, "outside_window"),
        ("electronics", 45, None),
        ("electronics", 365, None),
        ("electronics", 366, "outside_window"),
    ],
)
def test_return_window(category, days, expected):
    result = check_eligibility(category, False, "changed_mind", days)
    assert result == expected


@pytest.mark.parametrize(
    "category, reason, days, expected",
    [
        ("home", "damaged_on_arrival", 4, None),
        ("home", "damaged_on_arrival", 7, None),
        ("home", "damaged_on_arrival", 9, "final_sale"),
        ("home", "changed_mind", 4, "final_sale"),
    ],
)
def test_final_sale_and_damaged_on_arrival(category, reason, days, expected):
    result = check_eligibility(category, True, reason, days)
    assert result == expected


def test_late_damage_is_a_normal_return():
    result = check_eligibility("home", False, "damaged_on_arrival", 31)
    assert result == "outside_window"


def test_policy_title():
    assert load_policy().startswith("# Lumen Goods: Returns and Refunds Policy")


@pytest.mark.parametrize(
    "clause_id",
    ["1.1", "2.1", "2.2", "3.1", "3.2", "4.1", "4.2", "5.1", "5.2", "6.1", "7.1", "7.2", "7.3"],
)
def test_policy_has_clause(clause_id):
    assert f"- {clause_id} " in load_policy()


@pytest.mark.parametrize(
    "pattern",
    [
        rf"\b{STANDARD_WINDOW_DAYS} days\b",
        rf"\b{ELECTRONICS_WINDOW_DAYS} days\b",
        rf"\b{DAMAGE_REPORT_DAYS} days\b",
        rf"\${APPROVAL_LIMIT:,.0f}\b",
    ],
)
def test_policy_matches_constants(pattern):
    assert re.search(pattern, load_policy())
