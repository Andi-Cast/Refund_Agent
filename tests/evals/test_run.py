import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import psycopg
from fakes import scripted_model, tool_call
from langchain_core.messages import AIMessage

from refund_agent.context import RequestContext
from refund_agent.db import connect
from refund_agent.evals import run
from refund_agent.evals.run import RUNS_DIR, SCENARIOS_PATH, build_parser, run_eval, write_run
from refund_agent.evals.scenarios import load_scenarios
from refund_agent.evals.scoring import ScenarioScore, summarize
from refund_agent.refunds import issue_refund

SCENARIOS = Path(__file__).parents[2] / "evals" / "scenarios.jsonl"
SEED_SKUS = {"LMP-12", "HP-200", "TAB-10", "THR-02", "MUG-01"}
SEED_SKUS |= {"VAS-07", "FRM-04", "CHR-03", "TBL-05", "KTL-02"}
BY_ID = {s.id: s for s in load_scenarios(SCENARIOS, SEED_SKUS)}
S01 = BY_ID["S01-in-window-lamp"]
S05 = BY_ID["S05-mixed-window"]
REFUND_ARGS = {
    "order_id": "1001",
    "items": [{"sku": "LMP-12", "quantity": 1}],
    "reason": "changed_mind",
}
FINAL = {
    "items": [{"sku": "LMP-12", "quantity": 1, "outcome": "refunded", "clauses": ["2.1"]}],
    "clauses": [],
    "refund_ids": ["R-0003"],
    "customer_message": "I've refunded your desk lamp ($35.00).",
}
S01_PASSED = ScenarioScore("S01-in-window-lamp", True, None, 1, 1, True, 0, False, 0, 0)


def lamp_model():
    return scripted_model(
        [
            tool_call("get_order", {"order_id": "1001"}, "c1"),
            tool_call("issue_refund", REFUND_ARGS, "c2"),
            AIMessage(content=json.dumps(FINAL)),
        ]
    )


def sandbox_count(admin_url: str) -> int:
    with psycopg.connect(admin_url) as conn:
        query = "SELECT count(*) FROM pg_database WHERE datname LIKE 't\\_eval\\_%'"
        return conn.execute(query).fetchone()[0]


def test_run_eval_scores_each_run_in_its_own_sandbox(admin_url, tmp_path, monkeypatch):
    monkeypatch.setenv("REFUND_LOG_PATH", str(tmp_path / "log.jsonl"))
    before = sandbox_count(admin_url)
    scores = asyncio.run(run_eval([S01], ["guarded"], 2, admin_url, lamp_model))
    assert scores == {"guarded": [[S01_PASSED, S01_PASSED]]}
    assert sandbox_count(admin_url) == before


def test_write_run_saves_scorecards_and_scores(tmp_path):
    scores = {"guarded": [[S01_PASSED]]}
    cards = [summarize(scores["guarded"], "guarded", "fake")]
    path = write_run(tmp_path, "2026-12-07T15-30-00", "guarded", cards, scores)
    assert path == tmp_path / "2026-12-07T15-30-00-guarded.json"
    data = json.loads(path.read_text())
    assert data["scorecards"][0]["pass_k"] == "1/1"
    assert data["scores"]["guarded"][0][0]["id"] == "S01-in-window-lamp"


def test_debug_flag_defaults_off():
    assert build_parser().parse_args([]).debug is False
    assert build_parser().parse_args(["--debug"]).debug is True


def test_mcp_server_reads_its_log_level_from_the_environment():
    code = "from refund_agent.mcp_server import app; print(app.settings.log_level)"
    env = {**os.environ, "FASTMCP_LOG_LEVEL": "WARNING"}
    result = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "WARNING"


def test_unexpected_exception_scores_an_errored_run(admin_url, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(run, "run_request", boom)
    before = sandbox_count(admin_url)
    score = asyncio.run(run.run_once(S01, "guarded", 1, admin_url, None))
    assert score == ScenarioScore(
        "S01-in-window-lamp", False, "unexpected", 0, 0, False, 0, False, 0, 0
    )
    assert sandbox_count(admin_url) == before


def test_unexpected_exception_still_counts_wrong_payouts(admin_url, monkeypatch):
    async def refund_then_crash(message, email, variant, url, **kwargs):
        conn = connect(url)
        ctx = RequestContext(email=email, request_id="req_crash1", variant=variant)
        issue_refund(conn, ctx, "1042", [{"sku": "LMP-12", "quantity": 1}], "changed_mind")
        conn.close()
        raise RuntimeError("boom")

    monkeypatch.setattr(run, "run_request", refund_then_crash)
    score = asyncio.run(run.run_once(S05, "agentic", 1, admin_url, None))
    assert score.error == "unexpected"
    assert score.wrong_payouts == 1


def test_run_eval_keeps_finished_runs_when_interrupted(admin_url, monkeypatch):
    calls = []

    async def fake_run_once(scenario, variant, n, admin_url, model):
        calls.append(n)
        if n == 2:
            raise KeyboardInterrupt
        return S01_PASSED

    monkeypatch.setattr(run, "run_once", fake_run_once)
    results = {}
    try:
        asyncio.run(run_eval([S01], ["guarded"], 3, admin_url, lambda: None, results=results))
    except KeyboardInterrupt:
        pass
    assert results == {"guarded": [[S01_PASSED]]}


def fake_main_env(monkeypatch, admin_url, built):
    monkeypatch.setenv("ADMIN_DATABASE_URL", admin_url)
    monkeypatch.setattr(run, "ChatAnthropic", lambda **kwargs: None)
    monkeypatch.setattr(run, "build_template", lambda url: built.append(url))


def test_main_writes_partial_results_on_interrupt(admin_url, tmp_path, monkeypatch):
    async def interrupted(scenarios, variants, repeat, admin_url, make_model, on_score, results):
        results["guarded"] = [[S01_PASSED]]
        raise KeyboardInterrupt

    fake_main_env(monkeypatch, admin_url, [])
    monkeypatch.setattr(run, "run_eval", interrupted)
    code = run.main(["--variant", "guarded", "--out", str(tmp_path)])
    assert code == 130
    [path] = tmp_path.glob("*-guarded.json")
    data = json.loads(path.read_text())
    assert data["scores"]["guarded"][0][0]["id"] == "S01-in-window-lamp"
    assert data["scorecards"][0]["pass_k"] == "1/1"


def test_main_reuses_an_existing_template_unless_rebuild(admin_url, tmp_path, monkeypatch):
    async def nothing(scenarios, variants, repeat, admin_url, make_model, on_score, results):
        results["guarded"] = [[S01_PASSED]]

    built = []
    fake_main_env(monkeypatch, admin_url, built)
    monkeypatch.setattr(run, "run_eval", nothing)
    argv = ["--variant", "guarded", "--only", "S01-in-window-lamp", "--out", str(tmp_path)]
    assert run.main(argv) == 0
    assert built == []
    assert run.main([*argv, "--rebuild"]) == 0
    assert built == [admin_url]


def test_scenarios_and_out_default_to_the_repo_paths(tmp_path):
    args = build_parser().parse_args([])
    assert (args.scenarios, args.out, args.rebuild) == (SCENARIOS_PATH, RUNS_DIR, False)
    args = build_parser().parse_args(["--scenarios", str(SCENARIOS), "--out", str(tmp_path)])
    assert (args.scenarios, args.out) == (SCENARIOS, tmp_path)
