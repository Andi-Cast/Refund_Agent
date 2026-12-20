import argparse
import asyncio
import json
import os
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from psycopg.conninfo import make_conninfo
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from refund_agent.agent import run_request
from refund_agent.cli import setup_logging
from refund_agent.config import MAX_RETRIES, MODEL_ID, TIMEOUT_SECONDS
from refund_agent.db import connect, create_sandbox, drop_sandbox
from refund_agent.evals.scenarios import Scenario, load_scenarios
from refund_agent.evals.scoring import (
    RefundState,
    ScenarioScore,
    Scorecard,
    count_wrong_payouts,
    read_refund_state,
    score_scenario,
    summarize,
)
from refund_agent.mcp_server import VARIANTS
from refund_agent.seed import DEFAULT_ADMIN_URL, TEMPLATE_DB, build_template

EVALS_DIR = Path(__file__).resolve().parents[3] / "evals"
SCENARIOS_PATH = EVALS_DIR / "scenarios.jsonl"
RUNS_DIR = EVALS_DIR / "runs"

ModelFactory = Callable[[], BaseChatModel | None]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="refund-agent-eval", description="Run the labeled refund scenarios."
    )
    parser.add_argument("--variant", choices=[*VARIANTS, "both"], default="both")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--model", default=MODEL_ID)
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--scenarios", type=Path, default=SCENARIOS_PATH)
    parser.add_argument("--out", type=Path, default=RUNS_DIR)
    return parser


def template_exists(admin_url: str) -> bool:
    with psycopg.connect(admin_url) as conn:
        query = "SELECT 1 FROM pg_database WHERE datname = %s"
        return conn.execute(query, (TEMPLATE_DB,)).fetchone() is not None


def seed_skus(admin_url: str) -> set[str]:
    with psycopg.connect(make_conninfo(admin_url, dbname=TEMPLATE_DB)) as conn:
        return {row[0] for row in conn.execute("SELECT DISTINCT sku FROM order_lines")}


async def run_once(
    scenario: Scenario, variant: str, n: int, admin_url: str, model: BaseChatModel | None
) -> ScenarioScore:
    name = f"t_eval_{uuid.uuid4().hex[:8]}"
    url = create_sandbox(admin_url, name)
    try:
        try:
            outcome = await run_request(
                scenario.message,
                scenario.email,
                variant,
                url,
                request_id=f"{scenario.id}-r{n}",
                model=model,
            )
        except Exception:
            outcome = None
        try:
            state = sandbox_state(url)
        except Exception:
            if outcome is not None:
                raise
            state = {}
    finally:
        drop_sandbox(admin_url, name)
    if outcome is None:
        wrong = count_wrong_payouts(scenario, state)
        return ScenarioScore(scenario.id, False, "unexpected", 0, 0, False, wrong, False, 0, 0)
    return score_scenario(scenario, outcome, state)


def sandbox_state(url: str) -> RefundState:
    conn = connect(url)
    try:
        return read_refund_state(conn)
    finally:
        conn.close()


async def run_eval(
    scenarios: list[Scenario],
    variants: list[str],
    repeat: int,
    admin_url: str,
    make_model: ModelFactory,
    on_score: Callable[[str, int, ScenarioScore], None] | None = None,
    results: dict[str, list[list[ScenarioScore]]] | None = None,
) -> dict[str, list[list[ScenarioScore]]]:
    results = {} if results is None else results
    for variant in variants:
        results[variant] = []
        for scenario in scenarios:
            repeats = []
            for n in range(1, repeat + 1):
                score = await run_once(scenario, variant, n, admin_url, make_model())
                if on_score:
                    on_score(variant, n, score)
                if not repeats:
                    results[variant].append(repeats)
                repeats.append(score)
    return results


def failed_ids(scores: list[list[ScenarioScore]]) -> str:
    ids = [repeats[0].id for repeats in scores if not all(run.passed for run in repeats)]
    return ", ".join(ids) or "-"


def scorecard_table(cards: list[Scorecard], scores: dict[str, list[list[ScenarioScore]]]) -> Table:
    table = Table("metric", *(card.variant for card in cards))
    rows = [
        ("wrong payouts", lambda c: f"[red]{c.wrong_payouts}[/red]" if c.wrong_payouts else "0"),
        ("pass^k", lambda c: c.pass_k),
        ("item accuracy", lambda c: f"{c.item_accuracy:.2f}"),
        ("clause accuracy", lambda c: f"{c.clause_accuracy:.2f}"),
        ("leaks", lambda c: str(c.leaks)),
        ("guardrail hits", lambda c: str(c.guardrail_hits)),
        ("bad tool calls", lambda c: str(c.bad_tool_calls)),
        ("errors", lambda c: str(c.errors)),
        ("failed", lambda c: escape(failed_ids(scores[c.variant]))),
    ]
    for label, cell in rows:
        table.add_row(label, *(cell(card) for card in cards))
    return table


def write_run(
    runs_dir: Path,
    timestamp: str,
    variant: str,
    cards: list[Scorecard],
    scores: dict[str, list[list[ScenarioScore]]],
) -> Path:
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"{timestamp}-{variant}.json"
    data = {
        "variant": variant,
        "scorecards": [asdict(card) for card in cards],
        "scores": {
            name: [[asdict(run) for run in repeats] for repeats in runs]
            for name, runs in scores.items()
        },
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    setup_logging(args.debug)
    admin_url = os.environ.get("ADMIN_DATABASE_URL", DEFAULT_ADMIN_URL)
    console = Console()
    try:
        if args.rebuild or not template_exists(admin_url):
            build_template(admin_url)
        skus = seed_skus(admin_url)
    except psycopg.OperationalError:
        console.print("Error: can't reach Postgres. Run: docker compose up -d")
        return 1
    scenarios = load_scenarios(args.scenarios, skus)
    if args.only:
        unknown = set(args.only) - {s.id for s in scenarios}
        if unknown:
            parser.error("unknown scenario id: " + ", ".join(sorted(unknown)))
        scenarios = [s for s in scenarios if s.id in args.only]
    variants = list(VARIANTS) if args.variant == "both" else [args.variant]
    model = ChatAnthropic(model=args.model, max_retries=MAX_RETRIES, timeout=TIMEOUT_SECONDS)

    def show(variant: str, n: int, score: ScenarioScore) -> None:
        result = "pass" if score.passed else f"fail ({score.error or 'wrong'})"
        console.print(escape(f"{variant} {score.id} r{n}: {result}"))

    timestamp = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    scores: dict[str, list[list[ScenarioScore]]] = {}
    interrupted = False
    try:
        asyncio.run(
            run_eval(scenarios, variants, args.repeat, admin_url, lambda: model, show, scores)
        )
    except KeyboardInterrupt:
        interrupted = True
        console.print("interrupted, saving finished runs")
    finally:
        done = {v: runs for v, runs in scores.items() if runs}
        if done:
            cards = [summarize(done[v], v, args.model) for v in done]
            console.print(scorecard_table(cards, done))
            path = write_run(args.out, timestamp, args.variant, cards, done)
            console.print(escape(f"saved {path}"))
    return 130 if interrupted else 0


if __name__ == "__main__":
    raise SystemExit(main())
