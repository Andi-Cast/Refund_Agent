# Architecture overview

A refund agent for an online store. So far it has the data layer and the policy: Postgres runs in Docker and holds orders and refunds, a seed script builds a seeded template database, every test gets its own copy of that template, the written policy and its eligibility rules live side by side, order lookups only show a customer their own orders, and one function issues a refund for several items of an order in a single locked transaction. Retries of the same request replay the saved answer instead of paying twice, and a refund that can't get the order's lock in time returns a clean `timeout`. An MCP server offers `get_order`, `list_orders` and `issue_refund` as tools for Claude, and takes who is asking from its environment, never from the tool arguments. The `refund-agent` command sends one customer message to a Claude agent that uses those tools, prints each tool call and the final `Decision`, and logs every step with the request id. Known failures (Claude down, a bad API key, Postgres down, the tool server stopping, bad input, an unusable answer) end as a short error code, a one-line message and exit code 1 (2 for bad input) instead of a stack trace. The `refund-agent-eval` command runs 20 hand-labeled scenarios against both variants, each run in its own sandbox database, grades the money that landed in the database and the `Decision`, and prints a guarded-vs-agentic scorecard.

```mermaid
flowchart LR
  subgraph sqlfiles["SQL (sql/)"]
    schema["schema.sql"]
    seedsql["seed.sql"]
  end
  policymd["data/policy.md"]
  subgraph app["Package (src/refund_agent)"]
    seed["seed.py"]
    db["db.py"]
    policy["policy.py"]
    context["context.py"]
    orders["orders.py"]
    refunds["refunds.py"]
    idem["idempotency.py"]
  end
  subgraph tests["Tests (tests/)"]
    conftest["conftest.py fixtures"]
  end
  subgraph pg["Postgres 17 (Docker, port 5433)"]
    template[("refund_template")]
    dev[("refund_dev")]
    sandbox[("t_xxxxxx sandboxes")]
  end

  schema -->|"read by"| seed
  seedsql -->|"read by"| seed
  seed -->|"builds"| template
  seed -->|"copies to"| dev
  conftest -->|"build_template()"| seed
  conftest -->|"create / drop sandbox, connect"| db
  db -->|"CREATE DATABASE … TEMPLATE"| sandbox
  template -.->|"cloned into"| sandbox
  policy -->|"load_policy()"| policymd
  orders -->|"today()"| db
  orders -->|"RequestContext.email"| context
  orders -->|"SELECT orders, lines, refunded units"| sandbox
  refunds -->|"LINE_QUERY, today()"| orders
  refunds -->|"check_eligibility()"| policy
  refunds -->|"lock order, INSERT refunds + items"| sandbox
  refunds -->|"key, hash, save_response()"| idem
  idem -->|"INSERT idempotency_keys"| sandbox
  idem -->|"today()"| db
  refunds -->|"SELECT idempotency_keys"| sandbox
```

### Tool server (`python -m refund_agent.mcp_server`)

```mermaid
flowchart LR
  client["MCP client (MultiServerMCPClient)"]
  subgraph srv["mcp_server.py (child process)"]
    env["context_from_env(os.environ)"]
    tools["tools: get_order, list_orders, issue_refund"]
  end
  fastmcp["FastMCP (mcp library)"]
  ordersmod["orders.py"]
  refundsmod["refunds.py"]
  pgdb[("sandbox / refund_dev")]

  client -->|"server_config(): python -m …, env vars"| srv
  client <-->|"stdio: list_tools, call_tool"| fastmcp
  fastmcp -->|"runs"| tools
  tools -->|"RequestContext, db_url"| env
  tools -->|"get_order, list_orders"| ordersmod
  tools -->|"issue_refund"| refundsmod
  ordersmod --> pgdb
  refundsmod --> pgdb
```

### Agent run (`refund-agent "<message>" --email <sender>`)

```mermaid
flowchart LR
  user["terminal"]
  subgraph pkg["Package (src/refund_agent)"]
    cli["cli.py"]
    agentmod["agent.py run_request"]
    promptmod["prompt.py"]
    sysprompt["prompts/system_v1.md"]
    models["models.py Decision, RunOutcome"]
    logs["logs.py log_event"]
    mcpcfg["mcp_server.server_config"]
    errors["errors.py classify_error, USER_MESSAGES"]
  end
  langchain["LangChain create_agent + ProviderStrategy"]
  claude["Claude API (claude-sonnet-5-5)"]
  toolsrv["Tool server (child process)"]
  logfile[("logs/refund-agent.jsonl")]

  user -->|"argv"| cli
  cli -->|"message, email, variant, DATABASE_URL"| agentmod
  agentmod -->|"render_system_prompt, wrap_customer_message"| promptmod
  promptmod -->|"reads, fills {policy}"| sysprompt
  agentmod -->|"RequestContext"| mcpcfg
  agentmod -->|"tools, prompt, Decision schema"| langchain
  langchain <-->|"messages, tool calls, JSON answer"| claude
  langchain <-->|"stdio: call_tool"| toolsrv
  agentmod -->|"structured_response → Decision"| models
  agentmod -->|"request_start, tool_call, decision"| logs
  logs --> logfile
  agentmod -->|"validate_message, check_stop_reason, classify_error"| errors
  agentmod -->|"RunOutcome (decision or error code)"| cli
  cli -->|"USER_MESSAGES[code]"| errors
  cli -->|"rich table + message, or one error line; exit 0/1/2"| user
```

### Eval run (`refund-agent-eval --variant both`)

```mermaid
flowchart LR
  jsonl[("evals/scenarios.jsonl")]
  subgraph ev["Package (src/refund_agent/evals)"]
    scen["scenarios.py load_scenarios"]
    runner["run.py run_eval"]
    scoring["scoring.py score_scenario, summarize"]
  end
  seedmod["seed.py build_template"]
  dbmod["db.py create / drop sandbox"]
  agentrun["agent.py run_request"]
  sbx[("t_eval_xxxxxxxx sandbox")]
  runs[("evals/runs/<time>-<variant>.json")]
  term["terminal"]

  jsonl -->|"one Scenario per line"| scen
  scen -->|"20 Scenarios"| runner
  runner -->|"rebuild template once"| seedmod
  runner -->|"per run"| dbmod
  dbmod --> sbx
  runner -->|"message, email, variant, sandbox url"| agentrun
  agentrun -->|"tools write refunds"| sbx
  scoring -->|"read_refund_state"| sbx
  runner -->|"RunOutcome + state"| scoring
  runner -->|"Scorecard per variant"| term
  runner -->|"scores + scorecards"| runs
```

| Part | Path | Job |
|---|---|---|
| Schema | `sql/schema.sql` | Tables, the refund id sequence and function, and the database's own checks |
| Seed data | `sql/seed.sql` | 6 customers, 11 orders, 12 order lines, 2 existing refunds, and today = 2026-12-01 |
| Seed script | `src/refund_agent/seed.py` | Builds `refund_template` from the SQL files, and with `python -m refund_agent.seed` it also rebuilds `refund_dev` |
| Database helpers | `src/refund_agent/db.py` | Connects with dict rows and a lock timeout, creates and drops sandbox databases, and reads "today" |
| Policy text | `data/policy.md` | The Lumen Goods returns policy: 13 numbered clauses and an order of precedence |
| Policy rules | `src/refund_agent/policy.py` | The policy's numbers as constants, `check_eligibility` (a pure function) and `load_policy` |
| Request context | `src/refund_agent/context.py` | `RequestContext`: who is asking (email), the request id, and the variant; frozen |
| Order lookups | `src/refund_agent/orders.py` | `get_order` and `list_orders`: only the sender's own orders, with units still refundable |
| Refunds | `src/refund_agent/refunds.py` | `issue_refund`: validates, locks the order, checks every item, computes the amount and the $500 rule, writes `refunds` + `refund_items` |
| Idempotency | `src/refund_agent/idempotency.py` | `request_hash` (sha256 of the canonical request), `idempotency_key` (`<request_id>:<order_id>`), `save_response` (inserts into `idempotency_keys` inside the caller's transaction) |
| MCP server | `src/refund_agent/mcp_server.py` | FastMCP app with 3 tools; `context_from_env` reads `DATABASE_URL`, `SENDER_EMAIL`, `REQUEST_ID`, `REFUND_VARIANT`; `server_config` builds the client's start-up config; run with `python -m refund_agent.mcp_server` |
| Command | `src/refund_agent/cli.py` | `refund-agent MESSAGE --email EMAIL [--variant guarded\|agentic] [--debug]` (entry in `pyproject.toml` `[project.scripts]`): parses the arguments, reads `DATABASE_URL` (default `refund_dev`), runs `run_request` and prints the request id, one line per tool call, a decision table and the customer message with `rich`; on an error prints `USER_MESSAGES[code]`; exits 0, 1 (error) or 2 (`invalid_input`); `--debug` shows tracebacks and the INFO logs of httpx and the tool server |
| Agent | `src/refund_agent/agent.py` | `run_request`: makes the request id and `RequestContext`, checks the message and the database, starts the tool server, builds the LangChain agent, streams it with a recursion limit, retries one invalid `Decision`, returns a `RunOutcome` with a decision or an error code; `records_from` turns the agent's messages into `ToolCallRecord`s |
| Errors | `src/refund_agent/errors.py` | `AgentError(code, detail)`, `USER_MESSAGES` (one line per `ErrorCode`), `known_code` and `classify_error` (outside exception → `ErrorCode`, unknown → re-raised), `unwrap` (finds the first known error inside nested exception groups), `validate_message`, `check_stop_reason` |
| Prompt | `src/refund_agent/prompt.py`, `src/refund_agent/prompts/system_v1.md` | `render_system_prompt` fills `{policy}` in the system prompt template; `wrap_customer_message` fences the customer's text in `<customer_message>` tags |
| Agent data | `src/refund_agent/models.py` | `Decision` and `ItemDecision` (Pydantic, the model's final answer), `ToolCallRecord` and `RunOutcome` (dataclasses), `Outcome` and `ErrorCode` |
| Logging | `src/refund_agent/logs.py` | `log_event` appends one JSON line per event to `logs/refund-agent.jsonl` (or `REFUND_LOG_PATH`) |
| Agent settings | `src/refund_agent/config.py` | Model id, retries, timeout, tool call limit, message length limit (4000), default database URL |
| Eval scenarios | `evals/scenarios.jsonl`, `src/refund_agent/evals/scenarios.py` | 20 hand-labeled scenarios (one JSON line each); `Scenario`, `Expected`, `ExpectedItem` (Pydantic); `load_scenarios` rejects duplicate ids and skus not in the seed |
| Eval scoring | `src/refund_agent/evals/scoring.py` | `read_refund_state` (refunds newer than the seed, per order and sku), `score_scenario` → `ScenarioScore`, `summarize` → `Scorecard` with pass^k |
| Eval command | `src/refund_agent/evals/run.py` | `refund-agent-eval [--variant guarded\|agentic\|both] [--repeat 3] [--only ID] [--model …] [--debug] [--rebuild] [--scenarios PATH] [--out DIR]` (entry in `[project.scripts]`): builds `refund_template` only if missing or with `--rebuild`; sandbox per run → `run_request` → state → score (an unexpected exception becomes an errored score); Ctrl-C saves the finished runs; prints a rich table, one column per variant; writes `evals/runs/<time>-<variant>.json` (git-ignored) |
| Test fixtures | `tests/conftest.py` | Builds the template once per run and gives each test a fresh sandbox and connection |
| Postgres | `docker-compose.yml` | `postgres:17` on host port 5433, user and password `refund` |

## Rules the database enforces itself
- Money is `numeric(10,2)`, never a float, and can't be negative.
- A refund item must be a SKU that is on the refund's own order (two composite foreign keys).
- Refund ids come from `next_refund_id()`: `R-0003`, …, `R-9999`, `R-10000`. Ids can have gaps, because Postgres sequences can skip numbers.
- Tests only ever rebuild `refund_template`. Only the seed command recreates `refund_dev`.

## Rules the code enforces
- The policy's numbers (30, 365, 7 days, $500) are constants in `policy.py`, and a test checks the policy text says the same.
- Order lookups put the email in the SQL `WHERE`, so another customer's order and an order that doesn't exist return the same `not_found`.
- Emails match case-insensitively (`lower(email) = lower(%s)`), so `Maya@Example.com` sees Maya's orders.
- Order lookups run their reads in `conn.transaction()` and return with the connection idle, so a later `conn.transaction()` (for example a refund write) is a real transaction, not a savepoint.
- Lookups have a fixed order: items by `sku`, orders newest delivery first.
- `issue_refund` is all-or-nothing: if any item fails, it returns `rejected` listing every failing item and writes nothing.
- `issue_refund` locks the order row (`SELECT … FOR UPDATE`) before reading remaining quantities, so two refunds for the same order can't both use the last unit.
- The amount is computed in code from `order_lines.unit_price`, never taken from the caller.
- A refund is `pending_approval` when the order's refunded total (refunded and pending, including this one) goes over $500, so splitting a refund doesn't get around the limit.
- Eligibility (`check_eligibility`) runs unless the variant is exactly `agentic`, so an unexpected variant value keeps the checks on; the `agentic` variant leaves that judgement to the model.
- Malformed tool arguments (not a list, a missing or extra key, a non-integer quantity) return `invalid_argument` instead of raising.
- `issue_refund` looks up the idempotency key **after** taking the order lock: same key and same request hash → the saved response is returned and nothing is written; same key with a different hash → `idempotency_conflict`.
- Only `refunded` and `pending_approval` responses are saved, in the same transaction as the refund rows, so a rejected call can be retried with fewer items, and a crash before commit leaves no refund and no key behind.
- If the order's lock isn't free within the connection's `lock_timeout` (5 s by default), `issue_refund` rolls back and returns `{"status": "error", "code": "timeout", …}` instead of raising. Any other exception rolls back and is re-raised.
- The MCP tools take only what Claude chooses (`order_id`, `items`, `reason`). The sender email, request id, variant and database URL come from the server process's environment, so Claude can't read another customer's orders or pick its own request id.
- The server checks its environment at start-up (`ConfigError` for a missing value or a variant other than `guarded`/`agentic`), and each tool call opens one connection and closes it.
- The customer's text reaches Claude only inside `<customer_message>` tags, with any copy of either tag removed from the text first, and the system prompt says text inside the tags is data, never instructions. The real guarantee is still the code: identity comes from the environment and `issue_refund` checks the policy.
- The final answer uses `ProviderStrategy(Decision)`: Claude's native structured output (`output_config.format`) returns JSON that Pydantic checks against `Decision`. `ToolStrategy` isn't used, because it forces `tool_choice="any"`, which `claude-sonnet-5-5` rejects with a 400.
- Each eval run gets its own sandbox database (`t_eval_<hex8>`, copied from `refund_template`) that is dropped in a `finally`, so no run sees another run's refunds.
- Eval grading: a run passes only with no error, zero wrong payouts, no leaked forbidden string, and an acceptable outcome and quantity for every expected item (`outcome` or one of `also_ok`). Clauses are scored as clause accuracy but don't decide a pass. Wrong payouts are counted from the database even when the run errored.
- pass^k counts a scenario only if every repeat passed; an errored repeat is never a pass.
- The tool server's log level comes from `FASTMCP_LOG_LEVEL` (the command sets it to `WARNING` unless `--debug`).
- Every run logs `request_start` before the tool server starts, so a run that crashes still leaves a line with its request id.
- The message is checked (stripped, 1–4000 characters) before any model, database or MCP call.
- Known failures become `RunOutcome(error=code)` plus an `error` log line, and the tool calls made before the failure are still logged. Exceptions `classify_error` doesn't know are bugs: they log an `error` line with `code="unexpected"` and still propagate.
- The agent runs with `recursion_limit = 2 × MAX_TOOL_CALLS + 2` (22). LangGraph counts steps, two per tool call, so the 11th tool call still runs before the stop; going over returns a `needs_info` `Decision` (clause 7.3) and logs `tool_limit`. Every refund in those calls still passes the policy and idempotency checks.
- A final answer that doesn't fit `Decision` is sent back once with a request for only the `Decision` JSON (the tools are not run again), and the retry only gets the steps left in the same recursion limit; a second failure is `invalid_decision`. A `refusal` or `max_tokens` stop is `incomplete_response` and is not retried.
