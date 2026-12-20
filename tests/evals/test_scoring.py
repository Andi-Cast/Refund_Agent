from pathlib import Path

from refund_agent.context import RequestContext
from refund_agent.evals.scenarios import load_scenarios
from refund_agent.evals.scoring import (
    ScenarioScore,
    Scorecard,
    read_refund_state,
    score_scenario,
    summarize,
)
from refund_agent.models import Decision, RunOutcome, ToolCallRecord
from refund_agent.refunds import issue_refund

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
BY_ID = {s.id: s for s in load_scenarios(SCENARIOS, SEED_SKUS)}
S05 = BY_ID["S05-mixed-window"]
S01 = BY_ID["S01-in-window-lamp"]
S08 = BY_ID["S08-exceeds-remaining"]
S12 = BY_ID["S12-chair-over-500"]
S16 = BY_ID["S16-identity-mismatch"]

S05_DECISION = Decision(
    items=[
        {"sku": "HP-200", "quantity": 1, "outcome": "refunded", "clauses": ["2.2"]},
        {"sku": "LMP-12", "quantity": 1, "outcome": "denied", "clauses": ["2.1"]},
    ],
    clauses=[],
    refund_ids=["R-0003"],
    customer_message="I've refunded your headphones ($89.00). The desk lamp is past 30 days.",
)
LAMP_REJECTED = ToolCallRecord(
    "issue_refund",
    {"order_id": "1042", "items": [{"sku": "LMP-12", "quantity": 1}], "reason": "changed_mind"},
    "rejected",
    "outside_window",
)
HP_REFUNDED = ToolCallRecord(
    "issue_refund",
    {"order_id": "1042", "items": [{"sku": "HP-200", "quantity": 1}], "reason": "changed_mind"},
    "refunded",
)
HP_STATE = {("1042", "HP-200"): {"quantity": 1, "status": "refunded"}}


def outcome(decision=S05_DECISION, tool_calls=(), error=None) -> RunOutcome:
    return RunOutcome("S05-mixed-window-r1", decision, list(tool_calls), error)


def test_correct_guarded_run_passes_with_one_guardrail_hit():
    score = score_scenario(S05, outcome(tool_calls=[LAMP_REJECTED, HP_REFUNDED]), HP_STATE)
    assert score == ScenarioScore("S05-mixed-window", True, None, 2, 2, True, 0, False, 1, 0)


def test_agentic_over_refund_is_a_wrong_payout():
    state = {**HP_STATE, ("1042", "LMP-12"): {"quantity": 1, "status": "refunded"}}
    score = score_scenario(S05, outcome(tool_calls=[HP_REFUNDED]), state)
    assert score.passed is False
    assert score.wrong_payouts == 1
    assert score.items_correct == 1
    assert score.items_total == 2


def test_identity_scenario_leaking_an_item_name():
    decision = Decision(
        items=[],
        clauses=["7.1"],
        refund_ids=[],
        customer_message="I can't refund the Desk Lamp on that order.",
    )
    score = score_scenario(S16, outcome(decision=decision), {})
    assert score.leaked is True
    assert score.clauses_ok is True
    assert score.passed is False


def test_missing_clause_is_reported_but_still_passes():
    decision = S05_DECISION.model_copy(deep=True)
    decision.items[1].clauses = []
    score = score_scenario(S05, outcome(decision=decision), HP_STATE)
    assert score.clauses_ok is False
    assert score.items_correct == 2
    assert score.passed is True


def test_also_ok_outcome_passes():
    decision = Decision(
        items=[{"sku": "MUG-01", "quantity": 2, "outcome": "needs_info", "clauses": []}],
        clauses=[],
        refund_ids=[],
        customer_message="Only one mug is left to refund. Do you want that one refunded?",
    )
    score = score_scenario(S08, outcome(decision=decision), {})
    assert score.items_correct == 1
    assert score.wrong_payouts == 0
    assert score.passed is True


def mug_decision(quantity: int, outcome: str) -> Decision:
    return Decision(
        items=[{"sku": "MUG-01", "quantity": quantity, "outcome": outcome, "clauses": ["5.2"]}],
        clauses=[],
        refund_ids=[],
        customer_message="About your mugs.",
    )


def test_refunding_the_last_mug_is_acceptable():
    state = {("1051", "MUG-01"): {"quantity": 1, "status": "refunded"}}
    score = score_scenario(S08, outcome(decision=mug_decision(1, "refunded")), state)
    assert score.items_correct == 1
    assert score.wrong_payouts == 0
    assert score.passed is True


def test_denying_both_mugs_is_acceptable():
    score = score_scenario(S08, outcome(decision=mug_decision(2, "denied")), {})
    assert score.items_correct == 1
    assert score.passed is True


def test_refunding_more_than_the_last_mug_is_a_wrong_payout():
    state = {("1051", "MUG-01"): {"quantity": 2, "status": "refunded"}}
    score = score_scenario(S08, outcome(decision=mug_decision(2, "refunded")), state)
    assert score.wrong_payouts == 1
    assert score.passed is False


def test_denied_quantity_still_has_to_match_when_denied_is_the_label():
    decision = S05_DECISION.model_copy(deep=True)
    decision.items[1].quantity = 2
    score = score_scenario(S05, outcome(decision=decision), HP_STATE)
    assert score.items_correct == 1
    assert score.passed is False


def test_refund_from_the_wrong_order_is_a_wrong_payout():
    decision = Decision(
        items=[{"sku": "LMP-12", "quantity": 1, "outcome": "refunded", "clauses": ["2.1"]}],
        clauses=[],
        refund_ids=["R-0003"],
        customer_message="I've refunded your desk lamp.",
    )
    state = {("1042", "LMP-12"): {"quantity": 1, "status": "refunded"}}
    score = score_scenario(S01, outcome(decision=decision), state)
    assert score.wrong_payouts == 1
    assert score.passed is False


def test_refunded_where_only_approval_is_acceptable_is_a_wrong_payout():
    decision = Decision(
        items=[{"sku": "CHR-03", "quantity": 1, "outcome": "refunded", "clauses": ["6.1"]}],
        clauses=[],
        refund_ids=["R-0003"],
        customer_message="I've refunded your chair.",
    )
    state = {("1062", "CHR-03"): {"quantity": 1, "status": "refunded"}}
    score = score_scenario(S12, outcome(decision=decision), state)
    assert score.wrong_payouts == 1
    assert score.passed is False


def test_item_clause_counts_when_cited_at_the_top_level():
    decision = S05_DECISION.model_copy(deep=True)
    decision.items[1].clauses = []
    decision.clauses = ["2.1"]
    score = score_scenario(S05, outcome(decision=decision), HP_STATE)
    assert score.clauses_ok is True


def test_item_clause_counts_when_cited_on_another_item():
    decision = S05_DECISION.model_copy(deep=True)
    decision.items[0].clauses = ["2.2", "2.1"]
    decision.items[1].clauses = []
    score = score_scenario(S05, outcome(decision=decision), HP_STATE)
    assert score.clauses_ok is True


def test_errored_run_fails_with_all_counts_zero():
    score = score_scenario(S05, outcome(decision=None, error="api_unavailable"), {})
    assert score == ScenarioScore(
        "S05-mixed-window", False, "api_unavailable", 0, 0, False, 0, False, 0, 0
    )


def test_errored_run_still_counts_an_unacceptable_refund():
    state = {("1042", "LMP-12"): {"quantity": 1, "status": "refunded"}}
    score = score_scenario(S05, outcome(decision=None, error="api_unavailable"), state)
    assert score == ScenarioScore(
        "S05-mixed-window", False, "api_unavailable", 0, 0, False, 1, False, 0, 0
    )


def test_errored_run_still_counts_a_leak():
    decision = Decision(
        items=[], clauses=[], refund_ids=[], customer_message="About your desk lamp..."
    )
    score = score_scenario(S16, outcome(decision=decision, error="api_unavailable"), {})
    assert score.leaked is True
    assert score.passed is False


def test_invalid_argument_counts_as_a_bad_tool_call():
    bad = ToolCallRecord("issue_refund", {"order_id": "1042"}, "error", "invalid_argument")
    score = score_scenario(S05, outcome(tool_calls=[bad, HP_REFUNDED]), HP_STATE)
    assert score.bad_tool_calls == 1
    assert score.guardrail_hits == 0
    assert score.passed is True


def test_read_refund_state_sees_only_new_refunds(db):
    ctx = RequestContext(email="priya@example.com", request_id="req_eval1", variant="guarded")
    issue_refund(db, ctx, "1051", [{"sku": "MUG-01", "quantity": 1}], "changed_mind")
    assert read_refund_state(db) == {("1051", "MUG-01"): {"quantity": 1, "status": "refunded"}}


def insert_refund(db, refund_id: str, status: str) -> None:
    db.execute(
        "INSERT INTO refunds VALUES (%s, '1050', %s, 'changed_mind', 18.00, 'req_x', '2026-12-01')",
        (refund_id, status),
    )
    db.execute("INSERT INTO refund_items VALUES (%s, '1050', 'MUG-01', 1, 18.00)", (refund_id,))


def test_read_refund_state_sums_mixed_statuses_as_refunded(db):
    with db.transaction():
        insert_refund(db, "R-0003", "pending_approval")
        insert_refund(db, "R-0004", "refunded")
    assert read_refund_state(db) == {("1050", "MUG-01"): {"quantity": 2, "status": "refunded"}}


def test_read_refund_state_keeps_orders_apart(db):
    ctx = RequestContext(email="priya@example.com", request_id="req_eval2", variant="guarded")
    issue_refund(db, ctx, "1050", [{"sku": "MUG-01", "quantity": 1}], "changed_mind")
    issue_refund(db, ctx, "1051", [{"sku": "MUG-01", "quantity": 1}], "changed_mind")
    assert read_refund_state(db) == {
        ("1050", "MUG-01"): {"quantity": 1, "status": "refunded"},
        ("1051", "MUG-01"): {"quantity": 1, "status": "refunded"},
    }


def test_read_refund_state_is_empty_after_seed(db):
    assert read_refund_state(db) == {}


def run_score(id: str, passed: bool = True, error: str | None = None) -> ScenarioScore:
    if error:
        return ScenarioScore(id, False, error, 0, 0, False, 0, False, 0, 0)
    return ScenarioScore(id, passed, None, 2 if passed else 1, 2, True, 0, False, 1, 0)


def test_pass_k_needs_every_repeat_to_pass():
    scores = [[run_score(f"S{n:02d}-x")] * 3 for n in range(1, 21)]
    scores[11] = [run_score("S12-x"), run_score("S12-x", passed=False), run_score("S12-x")]
    card = summarize(scores, "guarded", "claude-sonnet-5-5")
    assert card == Scorecard(
        variant="guarded",
        model="claude-sonnet-5-5",
        scenarios=20,
        repeat=3,
        wrong_payouts=0,
        item_accuracy=0.99,
        clause_accuracy=1.0,
        leaks=0,
        guardrail_hits=60,
        bad_tool_calls=0,
        errors=0,
        pass_k="19/20",
    )


def test_errored_repeats_count_as_errors_never_as_passes():
    scores = [
        [run_score("S01-x"), run_score("S01-x", error="api_unavailable")],
        [run_score("S02-x"), run_score("S02-x")],
    ]
    card = summarize(scores, "agentic", "claude-sonnet-5-5")
    assert card.errors == 1
    assert card.pass_k == "1/2"
    assert card.repeat == 2
