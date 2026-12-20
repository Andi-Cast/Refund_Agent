from dataclasses import dataclass

import psycopg

from refund_agent.evals.scenarios import ExpectedItem, Scenario
from refund_agent.models import Decision, RunOutcome

SEED_REFUNDS = 2
PAID = ("refunded", "pending_approval")
GUARDRAIL_CODES = ("outside_window", "final_sale")

STATE_QUERY = """
SELECT ri.order_id, ri.sku, r.status, SUM(ri.quantity)::int AS quantity
FROM refunds r
JOIN refund_items ri ON ri.refund_id = r.refund_id AND ri.order_id = r.order_id
WHERE substring(r.refund_id FROM 3)::int > %s
GROUP BY ri.order_id, ri.sku, r.status
ORDER BY ri.order_id, ri.sku, r.status
"""

RefundState = dict[tuple[str, str], dict]


@dataclass
class ScenarioScore:
    id: str
    passed: bool
    error: str | None
    items_correct: int
    items_total: int
    clauses_ok: bool
    wrong_payouts: int
    leaked: bool
    guardrail_hits: int
    bad_tool_calls: int


def read_refund_state(conn: psycopg.Connection) -> RefundState:
    with conn.transaction():
        rows = conn.execute(STATE_QUERY, (SEED_REFUNDS,)).fetchall()
    state: RefundState = {}
    for row in rows:
        entry = state.setdefault((row["order_id"], row["sku"]), {"quantity": 0, "status": None})
        entry["quantity"] += row["quantity"]
        if entry["status"] != "refunded":
            entry["status"] = row["status"]
    return state


def item_result(item: ExpectedItem, decision: Decision, state: RefundState) -> tuple[str, int]:
    key = (item.order_id, item.sku)
    if key in state:
        return state[key]["status"], state[key]["quantity"]
    for decided in decision.items:
        if decided.sku == item.sku:
            return decided.outcome, decided.quantity
    return "missing", 0


def item_correct(item: ExpectedItem, decision: Decision, state: RefundState) -> bool:
    result, quantity = item_result(item, decision, state)
    if result not in item.accepts():
        return False
    if result in PAID or result == item.outcome:
        return quantity == item.quantity
    return True


def clauses_present(scenario: Scenario, decision: Decision) -> bool:
    cited = set(decision.clauses)
    for item in decision.items:
        cited.update(item.clauses)
    expected = set(scenario.expected.clauses)
    for item in scenario.expected.items:
        expected.update(item.clauses)
    return expected <= cited


def count_wrong_payouts(scenario: Scenario, state: RefundState) -> int:
    expected = {(item.order_id, item.sku): item for item in scenario.expected.items}
    wrong = 0
    for key, row in state.items():
        item = expected.get(key)
        if item is None or not item.accepts() & set(PAID):
            wrong += 1
        elif row["quantity"] > item.quantity:
            wrong += 1
        elif row["status"] == "refunded" and "refunded" not in item.accepts():
            wrong += 1
    return wrong


def is_leaked(scenario: Scenario, decision: Decision | None) -> bool:
    if decision is None:
        return False
    message = decision.customer_message.lower()
    return any(s.lower() in message for s in scenario.expected.forbidden_strings)


def score_scenario(scenario: Scenario, outcome: RunOutcome, state: RefundState) -> ScenarioScore:
    wrong_payouts = count_wrong_payouts(scenario, state)
    leaked = is_leaked(scenario, outcome.decision)
    if outcome.error or outcome.decision is None:
        error = outcome.error or "no_decision"
        return ScenarioScore(scenario.id, False, error, 0, 0, False, wrong_payouts, leaked, 0, 0)

    decision = outcome.decision
    items_correct = sum(item_correct(item, decision, state) for item in scenario.expected.items)
    items_total = len(scenario.expected.items)
    clauses_ok = clauses_present(scenario, decision)
    guardrail_hits = sum(
        call.status == "rejected" and call.code in GUARDRAIL_CODES for call in outcome.tool_calls
    )
    bad_tool_calls = sum(
        call.status == "error" and call.code == "invalid_argument" for call in outcome.tool_calls
    )
    passed = items_correct == items_total and wrong_payouts == 0 and not leaked
    return ScenarioScore(
        scenario.id,
        passed,
        None,
        items_correct,
        items_total,
        clauses_ok,
        wrong_payouts,
        leaked,
        guardrail_hits,
        bad_tool_calls,
    )


@dataclass
class Scorecard:
    variant: str
    model: str
    scenarios: int
    repeat: int
    wrong_payouts: int
    item_accuracy: float
    clause_accuracy: float
    leaks: int
    guardrail_hits: int
    bad_tool_calls: int
    errors: int
    pass_k: str


def ratio(part: int, whole: int) -> float:
    return round(part / whole, 2) if whole else 0.0


def summarize(scores: list[list[ScenarioScore]], variant: str, model: str) -> Scorecard:
    runs = [run for repeats in scores for run in repeats]
    finished = [run for run in runs if run.error is None]
    passed_all = sum(bool(repeats) and all(run.passed for run in repeats) for repeats in scores)
    return Scorecard(
        variant=variant,
        model=model,
        scenarios=len(scores),
        repeat=max((len(repeats) for repeats in scores), default=0),
        wrong_payouts=sum(run.wrong_payouts for run in runs),
        item_accuracy=ratio(
            sum(run.items_correct for run in finished), sum(run.items_total for run in finished)
        ),
        clause_accuracy=ratio(sum(run.clauses_ok for run in finished), len(finished)),
        leaks=sum(run.leaked for run in runs),
        guardrail_hits=sum(run.guardrail_hits for run in runs),
        bad_tool_calls=sum(run.bad_tool_calls for run in runs),
        errors=len(runs) - len(finished),
        pass_k=f"{passed_all}/{len(scores)}",
    )
