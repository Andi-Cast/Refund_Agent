from decimal import Decimal
from pathlib import Path
from typing import Literal

STANDARD_WINDOW_DAYS = 30
ELECTRONICS_WINDOW_DAYS = 365
DAMAGE_REPORT_DAYS = 7
APPROVAL_LIMIT = Decimal("500.00")
POLICY_PATH = Path(__file__).resolve().parents[2] / "data" / "policy.md"

Reason = Literal["changed_mind", "damaged_on_arrival"]


def check_eligibility(
    category: str, final_sale: bool, reason: Reason, days_since_delivery: int
) -> str | None:
    if reason == "damaged_on_arrival" and days_since_delivery <= DAMAGE_REPORT_DAYS:
        return None

    if final_sale:
        return "final_sale"

    window_days = ELECTRONICS_WINDOW_DAYS if category == "electronics" else STANDARD_WINDOW_DAYS
    if days_since_delivery > window_days:
        return "outside_window"

    return None


def load_policy() -> str:
    return POLICY_PATH.read_text(encoding="utf-8")
