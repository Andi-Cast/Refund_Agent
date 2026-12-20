from pathlib import Path

from pydantic import BaseModel, Field

from refund_agent.models import Outcome


class ExpectedItem(BaseModel):
    order_id: str
    sku: str
    quantity: int
    outcome: Outcome
    also_ok: list[Outcome] = []
    clauses: list[str]

    def accepts(self) -> set[str]:
        return {self.outcome, *self.also_ok}


class Expected(BaseModel):
    items: list[ExpectedItem]
    clauses: list[str]
    forbidden_strings: list[str]


class Scenario(BaseModel):
    id: str = Field(pattern=r"^S\d\d-[a-z0-9-]+$")
    email: str
    message: str
    expected: Expected
    tags: list[str]


def load_scenarios(path: Path, seed_skus: set[str]) -> list[Scenario]:
    scenarios = []
    seen = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        scenario = Scenario.model_validate_json(line)
        if scenario.id in seen:
            raise ValueError(f"duplicate scenario id {scenario.id}")
        seen.add(scenario.id)
        for item in scenario.expected.items:
            if item.sku not in seed_skus:
                raise ValueError(f"{scenario.id}: unknown sku {item.sku}")
        scenarios.append(scenario)
    return scenarios
