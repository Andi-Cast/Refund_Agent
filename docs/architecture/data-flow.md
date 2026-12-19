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

