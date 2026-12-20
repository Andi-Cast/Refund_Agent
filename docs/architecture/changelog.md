# Architecture changelog

Newest first. Only structural changes: parts added, removed or reconnected, and data shapes changed.

## 2026-12-20 · Ticket 08: eval harness with scenarios, scoring and pass^k
- **Added:** `src/refund_agent/evals/` (`scenarios.py`: `Scenario`, `load_scenarios`; `scoring.py`: `read_refund_state`, `ScenarioScore`, `score_scenario`, `Scorecard`, `summarize`; `run.py`: `run_eval` and the new entry point `refund-agent-eval` in `[project.scripts]`), `evals/scenarios.jsonl` (20 labeled scenarios), run files in `evals/runs/` (git-ignored)
- **Grading:** refund state keyed by `(order_id, sku)` (a refund from the wrong order is a wrong payout); `passed` gates on money, leaks and outcomes, while clauses are scored only; `also_ok` outcomes; an unexpected exception becomes an errored score and Ctrl-C saves finished runs; `refund_template` is rebuilt only if missing or with `--rebuild`; new options `--debug`, `--rebuild`, `--scenarios`, `--out`
- **Changed:** `mcp_server.py` passes `FASTMCP_LOG_LEVEL` to `FastMCP(log_level=…)`, so the server's INFO lines are hidden unless `--debug`; overview.md (fourth diagram "Eval run", 3 parts, 4 rules), data-flow.md (new journey "An eval run"), data-model.md (`Scenario`, `ScenarioScore`, `Scorecard`, 4 contracts)

## 2026-12-20 · Ticket 07: failure handling for the agent and command
- **Added:** `src/refund_agent/errors.py` (`AgentError`, `USER_MESSAGES`, `classify_error`, `unwrap`, `validate_message`, `check_stop_reason`), called by `agent.py` and `cli.py`; `MAX_MESSAGE_CHARS` in config.py; `--debug` flag
- **Changed:** `run_request` takes `server_config: dict | None`, checks the message and the database first, streams the agent with `recursion_limit` 22, retries one invalid `Decision`, and returns `RunOutcome(error=code)` for known failures; `main` returns an exit code (0, 1, 2); new log events `error` and `tool_limit`; overview.md (Errors part and edges, 4 rules), data-flow.md (new journey "When a run fails"), data-model.md (`ErrorCode`, 3 new contracts, `run_request` and `main` edges)

## 2026-12-19 · Ticket 06: agent, prompt, `Decision`, logging, `refund-agent` command
- **Added:** `cli.py` (new entry point `refund-agent`, via `[project.scripts]` in pyproject.toml), `agent.py` (`run_request`, `records_from`), `prompt.py` + `prompts/system_v1.md`, `models.py` (`Decision`, `ItemDecision`, `ToolCallRecord`, `RunOutcome`), `logs.py` (`log_event` → `logs/refund-agent.jsonl`), `config.py`; a new external service, the Claude API, reached through LangChain `create_agent` with `ProviderStrategy(Decision)`
- **Changed:** overview.md (third diagram "Agent run", 6 new parts, 3 rules), data-flow.md (new journey "A customer message end to end"), data-model.md (`Decision`, `ToolCallRecord`, `RunOutcome`, the log line, 6 function contracts)

## 2026-12-19 · Ticket 05: MCP server with context from the environment
- **Added:** `src/refund_agent/mcp_server.py` (FastMCP app with `get_order`, `list_orders`, `issue_refund`; `ConfigError`, `context_from_env`, `server_config`, `RefundItem`), a new entry point `python -m refund_agent.mcp_server` that calls `orders.py` and `refunds.py`; uses the `mcp` and `langchain-mcp-adapters` dependencies already in pyproject.toml
- **Changed:** overview.md (second diagram "Tool server", new part, 2 rules), data-flow.md (new journey "Claude calls a tool"), data-model.md (2 function contracts, the tools table, schema failures over MCP return `isError: true` instead of `invalid_argument`)

## 2026-12-18 · Ticket 04: refund safety (idempotency, concurrency, rollback, lock timeout)
- **Added:** `src/refund_agent/idempotency.py` (`request_hash`, `idempotency_key`, `save_response`), called by `issue_refund`; `issue_refund` now reads and writes `idempotency_keys`
- **Changed:** `issue_refund` replays the saved response for a retry, returns `idempotency_conflict` for a reused key with a different request, and returns `timeout` on `LockNotAvailable`; overview.md (new part, 4 edges, 3 rules), data-flow.md (key lookup, save, timeout and rollback in "Issuing a refund"), data-model.md (3 new contracts, 5 new `issue_refund` edges)

## 2026-12-10 · Ticket 03: `issue_refund` (quantities, money, approval, variants)
- **Added:** `src/refund_agent/refunds.py` (`issue_refund`), which reads `orders.LINE_QUERY` and `db.today()`, calls `policy.check_eligibility()` in the guarded variant, locks the order with `FOR UPDATE` and writes `refunds` + `refund_items`
- **Changed:** overview.md (new part, 3 edges, 6 refund rules), data-flow.md (issuing a refund), data-model.md (`issue_refund` contract, including malformed arguments and the checks-on-by-default variant rule)

## 2026-12-08 · Ticket 02: policy, eligibility rules, order lookup
- **Added:** `data/policy.md`; `src/refund_agent/policy.py` (constants, `check_eligibility`, `load_policy`); `src/refund_agent/context.py` (`RequestContext`); `src/refund_agent/orders.py` (`get_order`, `list_orders`), which calls `db.today()`
- **Changed:** overview.md (new parts and rules: case-insensitive email match, lookups leave the connection idle), data-model.md (`RequestContext`, policy constants, 4 function contracts)

## 2026-12-08 · Ticket 01: Postgres in Docker, schema, seed, sandbox databases (initial architecture)
- **Added:** Postgres 17 in Docker Compose; `sql/schema.sql` (7 tables, `refund_seq`, `next_refund_id()`); `sql/seed.sql`; `src/refund_agent/seed.py` (`build_template`); `src/refund_agent/db.py` (`connect`, `create_sandbox`, `drop_sandbox`, `today`, `DatabaseUnavailable`); `tests/conftest.py` fixtures (`admin_url`, `sandbox_url`, `db`)
- **Changed:** created overview.md, data-flow.md, data-model.md
