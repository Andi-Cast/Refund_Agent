# Data flow

The most important journeys through the system, step by step.

## Seeding the databases (`uv run python -m refund_agent.seed`)

```mermaid
sequenceDiagram
  actor Dev
  participant S as seed.py
  participant PG as Postgres (admin db)
  participant T as refund_template
  Dev->>S: python -m refund_agent.seed
  S->>PG: DROP refund_template, refund_dev (FORCE)
  S->>PG: CREATE DATABASE refund_template
  S->>T: schema.sql + seed.sql in one transaction
  alt SQL fails
    S->>PG: DROP refund_template
    S-->>Dev: error re-raised
  else SQL succeeds
    S->>PG: CREATE DATABASE refund_dev TEMPLATE refund_template
    S-->>Dev: "Built refund_template and refund_dev"
  end
```

## A test gets its own sandbox

```mermaid
sequenceDiagram
  participant P as pytest
  participant F as conftest.py
  participant D as db.py
  participant PG as Postgres
  P->>F: admin_url (once per run)
  F->>PG: connect (2 s timeout); port closed → skip all tests, other errors fail
  F->>PG: build_template() (refund_dev untouched)
  P->>F: sandbox_url (per test)
  F->>D: create_sandbox(admin_url, "t_a1b2c3")
  D->>PG: CREATE DATABASE t_a1b2c3 TEMPLATE refund_template
  D-->>F: conninfo string with dbname=t_a1b2c3
  P->>F: db (per test)
  F->>D: connect(url)
  D-->>F: Connection (dict rows, lock_timeout 5 s)
  Note over P: test runs against its own copy
  F->>D: drop_sandbox(admin_url, "t_a1b2c3")
  D->>PG: DROP DATABASE IF EXISTS t_a1b2c3 WITH (FORCE)
```

## Issuing a refund (`issue_refund`)

```mermaid
sequenceDiagram
  participant C as caller
  participant R as refunds.py
  participant I as idempotency.py
  participant PG as Postgres
  C->>R: issue_refund(conn, ctx, "1042", [{"sku": "HP-200", "quantity": 1}], "changed_mind")
  R->>R: validate args (shape, empty, quantity < 1, reason, duplicate sku)
  alt invalid
    R-->>C: {"status": "error", "code": "invalid_argument", …}
  end
  R->>I: idempotency_key(ctx, "1042"), request_hash(…)
  I-->>R: "req_8f3a21c0:1042", "b14a08ff…"
  R->>PG: BEGIN; SELECT order … FOR UPDATE (email must match)
  alt lock not free within lock_timeout
    R->>PG: ROLLBACK
    R-->>C: {"status": "error", "code": "timeout", "detail": "order 1042 is busy, try again"}
  end
  alt no row
    R-->>C: {"status": "not_found"} (nothing written)
  end
  R->>PG: SELECT request_hash, response FROM idempotency_keys WHERE key = …
  alt key found, same hash (a retry)
    R-->>C: the saved response, unchanged (nothing written)
  else key found, different hash
    R-->>C: {"status": "error", "code": "idempotency_conflict", …} (nothing written)
  end
  R->>PG: today(), LINE_QUERY (remaining per sku)
  R->>R: per item: unknown_sku → exceeds_remaining → eligibility (unless agentic)
  alt any item fails
    R-->>C: {"status": "rejected", "items": [every failing item]} (nothing written, not saved)
  end
  R->>PG: SUM(refunds.amount) for the order
  R->>R: amount = Σ unit_price × quantity; > $500 total → pending_approval
  R->>PG: INSERT refunds RETURNING refund_id; INSERT refund_items
  R->>I: save_response(conn, key, hash, response)
  I->>PG: INSERT idempotency_keys (same transaction)
  R->>PG: COMMIT (any exception before this → ROLLBACK of all three tables, re-raised)
  R-->>C: {"status": "refunded", "refund_id": "R-0003", "amount": "89.00", …}
```

## Claude calls a tool (`mcp_server.py` over stdio)

```mermaid
sequenceDiagram
  participant A as agent (MCP client)
  participant S as mcp_server.py (child process)
  participant R as refunds.py
  participant PG as Postgres
  A->>S: start: python -m refund_agent.mcp_server, env from server_config(db_url, ctx)
  S->>S: context_from_env(os.environ); bad env → ConfigError, process exits
  A->>S: list_tools
  S-->>A: get_order(order_id), list_orders(), issue_refund(order_id, items, reason)
  A->>S: call_tool issue_refund {"order_id": "1042", "items": [{"sku": "HP-200", "quantity": 1}], "reason": "changed_mind"}
  S->>S: Pydantic checks items; context_from_env(os.environ) → db_url, RequestContext
  S->>PG: connect(db_url)
  S->>R: issue_refund(conn, ctx, "1042", [{"sku": "HP-200", "quantity": 1}], "changed_mind")
  R-->>S: {"status": "refunded", "refund_id": "R-0003", …}
  S->>PG: close
  S-->>A: the dict as JSON text in result.content[0].text
  A->>S: session ends → the process stops
```

## A customer message end to end (`refund-agent`)

```mermaid
sequenceDiagram
  actor U as terminal
  participant C as cli.py
  participant A as agent.py
  participant L as LangChain agent
  participant M as Claude API
  participant S as tool server
  U->>C: refund-agent "return both things from order 1042" --email maya@example.com
  C->>A: run_request(message, "maya@example.com", "guarded", DATABASE_URL)
  A->>A: request_id = "req_5d67e151", RequestContext, log request_start
  A->>S: start (server_config), load_mcp_tools → get_order, list_orders, issue_refund
  A->>L: create_agent(model, tools, system prompt with policy, ProviderStrategy(Decision))
  A->>L: ainvoke(<customer_message>…</customer_message>)
  L->>M: messages + tool schemas + Decision JSON schema
  M-->>L: tool call get_order {"order_id": "1042"}
  L->>S: call_tool get_order
  S-->>L: {"status": "ok", "order": {…}}
  L->>M: tool result
  M-->>L: tool call issue_refund {HP-200 ×1, changed_mind}
  L->>S: call_tool issue_refund
  S-->>L: {"status": "refunded", "refund_id": "R-0003", …}
  L->>M: tool result
  M-->>L: JSON matching Decision (HP-200 refunded, LMP-12 denied)
  L-->>A: {"messages": […], "structured_response": Decision(…)}
  A->>S: session ends → the process stops
  A->>A: records_from(messages), log tool_call ×2, log decision
  A-->>C: RunOutcome(request_id, decision, tool_calls)
  C-->>U: request id, tool lines, decision table, refunds: R-0003, customer message
```

## An eval run (`refund-agent-eval --variant both`)

```mermaid
sequenceDiagram
  actor U as terminal
  participant R as evals/run.py
  participant DB as Postgres
  participant A as agent.py
  participant S as evals/scoring.py
  U->>R: refund-agent-eval --variant both --repeat 3
  R->>DB: build_template if refund_template is missing (or --rebuild), read seed skus
  R->>R: load_scenarios(evals/scenarios.jsonl) → 20 Scenarios
  loop each variant × scenario × repeat
    R->>DB: create_sandbox t_eval_1a2b3c4d
    R->>A: run_request(message, email, variant, sandbox url, request_id="S05-mixed-window-r1")
    A-->>R: RunOutcome
    R->>DB: read_refund_state → {("1042", "HP-200"): {"quantity": 1, "status": "refunded"}}
    R->>DB: drop_sandbox (in finally)
    R->>S: score_scenario(scenario, outcome, state) → ScenarioScore
  end
  R->>S: summarize(scores, variant, model) → Scorecard
  R-->>U: table: wrong payouts, pass^k, accuracies, leaks, failed ids
  R->>R: write evals/runs/2026-12-20T12-24-40-both.json
```

## When a run fails (`refund-agent` with Postgres stopped)

```mermaid
sequenceDiagram
  actor U as terminal
  participant C as cli.py
  participant A as agent.py
  participant E as errors.py
  participant D as Postgres
  U->>C: refund-agent "Return order 1042" --email maya@example.com
  C->>A: run_request(…)
  A->>A: log request_start
  A->>E: validate_message("Return order 1042") → ok
  A->>D: connect(db_url)
  D-->>A: DatabaseUnavailable
  A->>E: classify_error(exc) → "database_unavailable"
  A->>A: log tool_call for any calls so far, log error (code, detail)
  A-->>C: RunOutcome(decision=None, error="database_unavailable")
  C->>E: USER_MESSAGES["database_unavailable"]
  C-->>U: Error: can't reach Postgres. Run: docker compose up -d (exit 1)
```
The same path handles a Claude API error, the tool server stopping, an invalid `Decision` after one retry, and a `refusal` or `max_tokens` stop: only the code and the message change. A blank or too-long message stops at `validate_message` and exits with 2. Going over the tool call limit is not an error: it returns a `needs_info` `Decision` and exits with 0.
