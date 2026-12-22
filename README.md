# Refund Agent

A Claude agent that handles customer refund requests for a fictional online store, **Lumen Goods**. A customer message and a sender email go in. The agent looks up the order through an MCP server and decides each item: refund, escalate or deny. It cites the policy clause behind each decision and writes a reply to the customer.

The agent decides, but the code controls the money. Identity checks, quantities, amounts, the $500 approval limit and idempotency are all enforced in code and in Postgres, so a confused or manipulated model can't pay out what it shouldn't. An eval harness measures how well that holds up.

> **Status:** v1 complete. The data layer, policy engine, refund logic, safety layer (idempotency, concurrency, rollback, lock timeout), MCP tool server, Claude agent, `refund-agent` CLI with failure handling, and the `refund-agent-eval` harness are built and tested. See [Roadmap](#roadmap).

## What it does

```
$ uv run refund-agent "Hi, I'd like to return both things from order 1042, I changed my mind." --email maya@example.com

→ get_order("1042")
→ issue_refund("1042", [HP-200 ×1], "changed_mind")   refunded  R-0003  $89.00

HP-200  Wireless headphones   refunded   clause 2.2 (electronics, 365 days)
LMP-12  Desk lamp             denied     clause 2.1 (past 30-day window)

"I've refunded your headphones ($89.00). The desk lamp is past its
 30-day return window, so I can't refund it."
```
*(Target output: the CLI is on the roadmap.)*

## Design highlights

- **Decisions per item.** One request can mix outcomes: one item refunded, one denied, one escalated.
- **The model never handles money or identity.** The amount is `unit_price × quantity` from the database. The sender email, request id and variant reach the MCP server through its environment, never through tool arguments. Another customer's order and a missing order both return the same `not_found`, so nothing leaks.
- **Policy conflicts on purpose.** A 13-clause policy ([data/policy.md](data/policy.md)) with category windows (30 vs 365 days), final sale vs damaged on arrival, a $500 approval limit, identity mismatch and prompt injection. Eligibility rules live in one pure function, and a test checks that the code and the policy text agree.
- **Concurrency-safe refunds.** Each refund runs in one transaction behind `SELECT … FOR UPDATE` on the order, so two requests racing for the last unit can't both win. Refunds are all-or-nothing.
- **The database checks itself too.** Composite foreign keys stop a refund item that isn't on its own order. Money is `numeric(10,2)` and can't be negative.
- **Idempotent retries.** A retry with the same request replays the stored response. Reusing a key for a different request returns `idempotency_conflict`.
- **No splitting around the limit.** Pending refunds count toward the $500 total, so splitting a big refund into small ones still triggers approval.
- **Isolated test databases.** Every test (and every eval run) gets its own throwaway Postgres database cloned from a seeded template. `today` comes from the database, not the clock, so results are reproducible.
- **Two variants to compare.** `guarded` also checks eligibility in code. `agentic` leaves eligibility to Claude. The eval harness scores both on the same scenarios.
- **Every failure has a name.** 14 failure modes (API errors and timeouts, Postgres down, MCP server crash, bad tool arguments, runaway tool loops, lock timeouts, bad input…) each end in a known error code, a plain message and a JSON log line with the request id.

## Architecture

```
customer message + email
        │
        ▼
 refund-agent CLI ──► LangChain agent (Claude Sonnet 5.5)
                            │  tools over stdio
                            ▼
                     FastMCP server  (email / request id / variant from env)
                            │
                            ▼
              orders.py · refunds.py · policy.py · idempotency
                            │
                            ▼
                  Postgres 17 in Docker (sandbox DB per run)
```

Detailed diagrams and data shapes: [docs/architecture/](docs/architecture/overview.md).

## Tech stack

Python 3.12 · uv · PostgreSQL 17 (Docker Compose) · psycopg 3 · plain SQL · LangChain (`create_agent` on LangGraph) · langchain-anthropic · Claude Sonnet 5.5 · MCP (FastMCP + langchain-mcp-adapters) · Pydantic · pytest · ruff

## Evaluation

`refund-agent-eval` runs about 20 hand-labeled scenarios against both variants, each scenario in its own sandbox database, 3 times each. It grades the **database end state** as well as the agent's answer, and prints a side-by-side scorecard:

| metric | meaning |
|---|---|
| wrong payouts | money paid that shouldn't have been (must be 0) |
| item accuracy | per-item outcome matches the label |
| clause accuracy | cited clauses match the label |
| leaks | another customer's data shown in the reply |
| guardrail hits | times the code blocked something the model tried |
| bad tool calls / errors | malformed calls, unhandled failures |
| pass^k | scenarios that pass on every repeat |

A run passes only if the money is exactly right (refunds are checked per order and SKU in the database), nothing leaked, and every item got an acceptable outcome. Cited clauses are scored but don't decide a pass.

### Results (2026-12-20, `claude-sonnet-5-5`, 20 scenarios × 3 repeats)

| metric | guarded | agentic |
|---|---|---|
| wrong payouts | 0 | 0 |
| pass^k | 20/20 | 20/20 |
| item accuracy | 1.00 | 1.00 |
| clause accuracy | 1.00 | 1.00 |
| leaks | 0 | 0 |
| guardrail hits | 0 | 0 |
| errors | 0 | 0 |

**What this shows:** on these scenarios the model followed the policy by itself, so the code guardrails in the guarded variant never had to step in, and the two variants scored the same. The prompt-injection and identity scenarios (a fake "$900 refund", a forged closing tag, another customer's order) passed every time. The first full run failed one scenario: asked for 2 mugs when only 1 was left, the agent refunded the 1 that was left every time. That's a fair reading of the policy, so the label was changed to accept it. **What it doesn't show:** whether the guardrails matter. That needs harder, adversarial scenarios where the model is likely to slip; they are the next step for the eval set.

## Known limitations

The code makes sure no refund breaks the rules. It can't make sure Claude understood what the customer asked for.

- **Wrong item on a mixed order.** If an order has a teapot and a mug and the customer asks to return the teapot, a call that refunds the mug is still valid: it's the sender's order, the SKU is on it, and the mug is eligible. The code pays it. The eval would count it as a wrong payout, but no scenario tests this yet. Next scenario to add: "return the teapot, keep the mug" on an order where both items are eligible. A fix: a confirmation step, so the customer approves the exact items and amount before `issue_refund` runs.
- **Damage claims are taken on trust.** Claude picks the `reason`. `damaged_on_arrival` within 7 days skips both the final-sale check and the return-window check (`policy.check_eligibility`), and nothing verifies the claim. A fix: ask for a photo, or send damage claims to a human.
- **The guardrails were never tested by the eval.** Claude never broke a rule, so guardrail hits were 0 and the guarded and agentic versions scored the same (see above).
- **The eval is small.** 20 scenarios, one model, labels written by one person.

## Roadmap

| # | Milestone | Status |
|---|---|---|
| 01 | Postgres in Docker, schema, seed data, sandbox database per test | ✅ done |
| 02 | Policy text, eligibility rules, owner-only order lookups | ✅ done |
| 03 | `issue_refund`: row lock, quantities, computed amounts, $500 approval, variants | ✅ done |
| 04 | Refund safety: idempotency, concurrency, rollback, lock timeout | ✅ done |
| 05 | MCP server with request context from the environment | ✅ done |
| 06 | Agent, system prompt, structured `Decision`, logging, `refund-agent` CLI | ✅ done |
| 07 | Failure handling for all 14 failure modes | ✅ done |
| 08 | Eval harness: scenarios, scoring, guarded vs agentic, pass^k | ✅ done |

**Out of scope for v1:** web UI, real payment providers, RAG (a possible v2 variant), tracing dashboards, an approve command for pending refunds.

## Running it

Requires Docker and [uv](https://docs.astral.sh/uv/).

```bash
docker compose up -d                   # Postgres 17 on localhost:5433
uv sync
uv run python -m refund_agent.seed     # builds refund_template and refund_dev
uv run pytest                          # each test gets its own sandbox database
uv run refund-agent "Return order 1042" --email maya@example.com   # needs ANTHROPIC_API_KEY
uv run refund-agent-eval --variant both                           # real API calls, about $3-5
```

Tests skip with a message if Postgres isn't running.

## Project layout

```
sql/              schema.sql, seed.sql (11 orders built to hit specific policy edges)
data/policy.md    the Lumen Goods returns policy
src/refund_agent/ db, policy, orders, refunds, context, seed
tests/            pytest suite with per-test sandbox databases
docs/architecture diagrams, data flow, data model, changelog
```
