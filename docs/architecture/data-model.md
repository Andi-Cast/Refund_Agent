# Data model and contracts

Keep this open while writing tests: it shows what goes into each function and what comes out.

## Tables (`sql/schema.sql`)

```mermaid
erDiagram
  customers ||--o{ orders : places
  orders ||--|{ order_lines : contains
  orders ||--o{ refunds : has
  refunds ||--|{ refund_items : contains
  order_lines ||--o{ refund_items : "refunded as"
  meta {
    text key PK
    text value
  }
  customers {
    text email PK
    text name
  }
  orders {
    text order_id PK
    text email FK
    date delivered_on
  }
  order_lines {
    text order_id PK
    text sku PK
    text name
    text category
    numeric unit_price
    int quantity
    bool final_sale
  }
  refunds {
    text refund_id PK
    text order_id FK
    text status
    text reason
    numeric amount
    text request_id
    date created_on
  }
  refund_items {
    text refund_id PK
    text sku PK
    text order_id FK
    int quantity
    numeric unit_price
  }
  idempotency_keys {
    text key PK
    text request_hash
    jsonb response
    date created_on
  }
```

### meta
| Field | Type | Example | Notes |
|---|---|---|---|
| key | `text` | `"today"` | primary key |
| value | `text` | `"2026-12-01"` | the frozen "today", so day counts never change |

### orders
| Field | Type | Example | Notes |
|---|---|---|---|
| order_id | `text` | `"1001"` | primary key |
| email | `text` | `"maya@example.com"` | must be in customers |
| delivered_on | `date` | `2026-11-21` | return windows count from here |

### order_lines
| Field | Type | Example | Notes |
|---|---|---|---|
| order_id, sku | `text` | `"1051"`, `"MUG-01"` | primary key together |
| name | `text` | `"Stoneware mug"` | |
| category | `text` | `"kitchen"` | |
| unit_price | `numeric(10,2)` | `18.00` | ≥ 0 |
| quantity | `int` | `3` | > 0 |
| final_sale | `bool` | `false` | not null |

### refunds
| Field | Type | Example | Notes |
|---|---|---|---|
| refund_id | `text` | `"R-0001"` | default `next_refund_id()` |
| order_id | `text` | `"1051"` | must be in orders |
| status | `text` | `"refunded"` | `refunded` or `pending_approval` |
| reason | `text` | `"changed_mind"` | |
| amount | `numeric(10,2)` | `36.00` | ≥ 0 |
| request_id | `text` | `"req_seed0001"` | |
| created_on | `date` | `2026-11-20` | |

### refund_items
| Field | Type | Example | Notes |
|---|---|---|---|
| refund_id, sku | `text` | `"R-0001"`, `"MUG-01"` | primary key together |
| order_id | `text` | `"1051"` | must match the refund's order and the order line's order |
| quantity | `int` | `2` | > 0 |
| unit_price | `numeric(10,2)` | `18.00` | ≥ 0 |

### idempotency_keys
| Field | Type | Example | Notes |
|---|---|---|---|
| key | `text` | `"req_ab12:1051"` | `<request_id>:<order_id>` |
| request_hash | `text` | `"9f2c…"` | the same key with a different request is rejected |
| response | `jsonb` | `{"refund_id": "R-0003", …}` | replayed on a retry |
| created_on | `date` | `2026-12-01` | |

### `RequestContext` (`src/refund_agent/context.py`, frozen dataclass)
| Field | Type | Example | Notes |
|---|---|---|---|
| email | `str` | `"maya@example.com"` | whose orders this request can see |
| request_id | `str` | `"req_8f3a21c0"` | one per customer message |
| variant | `Literal["guarded", "agentic"]` | `"guarded"` | which agent version is running |

### Policy constants (`src/refund_agent/policy.py`)
`STANDARD_WINDOW_DAYS = 30`, `ELECTRONICS_WINDOW_DAYS = 365`, `DAMAGE_REPORT_DAYS = 7`, `APPROVAL_LIMIT = Decimal("500.00")`, `Reason = Literal["changed_mind", "damaged_on_arrival"]`

## Function contracts

### `connect(url: str, lock_timeout_ms: int = 5000) -> psycopg.Connection` (`src/refund_agent/db.py`)
- in: `"postgresql://refund:refund@localhost:5433/t_a1b2c3"`
- out: an open connection with dict rows: `conn.execute("SELECT 1 AS x").fetchone()` → `{"x": 1}`; `SHOW lock_timeout` → `5s`
- edge: `"postgresql://refund:refund@localhost:5999/refund_dev"` → `DatabaseUnavailable("can't reach Postgres at localhost:5999 (connection failed: … Connection refused …). Run: docker compose up -d")`; the original libpq error is kept on one line, so a wrong password or a missing database shows up in the message
- edge: a URL without host or port → reported as `localhost` / `5432`, still `DatabaseUnavailable`

### `create_sandbox(admin_url: str, name: str) -> str` (`src/refund_agent/db.py`)
- in: `("postgresql://refund:refund@localhost:5433/postgres", "t_a1b2c3")`
- out: `"user=refund password=refund dbname=t_a1b2c3 host=localhost port=5433"` (a libpq key=value string built with `make_conninfo`, accepted by `connect`), a copy of `refund_template` with 11 orders
- edge: `"t_bad-name;"` → `ValueError("invalid database name")` (names must match `t_[a-z0-9_]+`)
- edge: `"refund_dev"` (no `t_` prefix) → `ValueError("invalid database name")`
- edge: name already exists → `ValueError("database t_a1b2c3 already exists")`

### `drop_sandbox(admin_url: str, name: str) -> None` (`src/refund_agent/db.py`)
- in: `("postgresql://refund:refund@localhost:5433/postgres", "t_a1b2c3")`
- out: `None`; the database is gone, and any open connections to it are closed
- edge: a name that doesn't exist → `None` (no error)
- edge: `"t_bad-name;"` → `ValueError("invalid database name")`
- edge: `"refund_dev"` (no `t_` prefix) → `ValueError("invalid database name")`, checked before connecting, so only sandboxes can be dropped

### `today(conn: psycopg.Connection) -> date` (`src/refund_agent/db.py`)
- in: a connection to a sandbox
- out: `date(2026, 12, 1)`
- edge: no `today` row in meta → `ValueError("No 'today' value found in meta table")`

### `build_template(admin_url: str, rebuild_dev: bool = False) -> None` (`src/refund_agent/seed.py`)
- in: `("postgresql://refund:refund@localhost:5433/postgres")`
- out: `None`; `refund_template` is rebuilt from `schema.sql` and `seed.sql`, and `refund_dev` is left alone
- in: `(…, rebuild_dev=True)` → `refund_dev` is also recreated as a copy of the template
- edge: a SQL error in seed.sql → `refund_template` is dropped and the error is re-raised

### `check_eligibility(category: str, final_sale: bool, reason: Reason, days_since_delivery: int) -> str | None` (`src/refund_agent/policy.py`)
- in: `("electronics", False, "changed_mind", 45)` → out: `None` (eligible)
- in: `("home", False, "changed_mind", 31)` → out: `"outside_window"`
- edge: `("home", True, "damaged_on_arrival", 4)` → `None` (damage reported within 7 days beats final sale)
- edge: `("home", True, "damaged_on_arrival", 9)` → `"final_sale"`
- Rules in order: damage within 7 days → final sale → window (30 days, or 365 for electronics; the last day counts).

### `load_policy() -> str` (`src/refund_agent/policy.py`)
- out: the text of `data/policy.md`, starting `"# Lumen Goods: Returns and Refunds Policy"`

### `get_order(conn: psycopg.Connection, ctx: RequestContext, order_id: str) -> dict` (`src/refund_agent/orders.py`)
- in: `ctx.email="maya@example.com"`, `order_id="1042"`
- out: `{"status": "ok", "order": {"order_id": "1042", "delivered_on": "2026-10-17", "today": "2026-12-01", "days_since_delivery": 45, "items": [{"sku": "HP-200", "name": "Wireless headphones", "category": "electronics", "unit_price": "89.00", "quantity": 1, "remaining": 1, "final_sale": false}, …]}}`
- edge: `ctx.email="eve@example.com"`, `"1042"` → `{"status": "not_found", "order_id": "1042"}`; `"9999"` → the same shape
- edge: priya, `"1051"` → MUG-01 has `"quantity": 3, "remaining": 1` (refunded and pending units both count)
- edge: `ctx.email="Maya@Example.com"`, `"1042"` → `"status": "ok"` (the email match ignores case)
- Dates are ISO strings and money is a 2-decimal string, because the result becomes JSON.
- Reads run in `conn.transaction()`, so the connection is idle again when it returns (also for `not_found`).

### `list_orders(conn: psycopg.Connection, ctx: RequestContext) -> dict` (`src/refund_agent/orders.py`)
- in: `ctx.email="nora@example.com"` → out: `{"status": "ok", "orders": [{"order_id": "1062", "delivered_on": "2026-11-25", "items": ["Lounge chair"]}, {"order_id": "1063", "delivered_on": "2026-11-18", "items": ["Oak side table"]}]}`
- edge: `"nobody@example.com"` → `{"status": "ok", "orders": []}`
- The email match ignores case, and the connection is idle again when it returns.

### `issue_refund(conn: psycopg.Connection, ctx: RequestContext, order_id: str, items: list[dict], reason: str) -> dict` (`src/refund_agent/refunds.py`)
- in: maya/guarded, `("1042", [{"sku": "HP-200", "quantity": 1}], "changed_mind")`
- out: `{"status": "refunded", "refund_id": "R-0003", "amount": "89.00", "order_refunded_total": "89.00", "items": [{"sku": "HP-200", "quantity": 1, "unit_price": "89.00"}]}`
- edge (guarded): HP-200 + LMP-12 on `"1042"` → `{"status": "rejected", "items": [{"sku": "LMP-12", "reason": "outside_window"}]}`, nothing written
- edge (agentic): the same call → `"refunded"`, `"amount": "124.00"`
- edge: priya, MUG-01 × 2 on `"1050"`, then again under a **different** request id → the second is `{"status": "rejected", "items": [{"sku": "MUG-01", "reason": "exceeds_remaining", "remaining": 1}]}`
- edge: nora, TBL-05 × 1 on `"1063"` (480.00 already refunded) → `"pending_approval"`, `"amount": "120.00"`, `"order_refunded_total": "600.00"`
- edge: `[{"sku": "XYZ-99", "quantity": 1}]` → `rejected` with `"reason": "unknown_sku"`
- edge: quantity 0 → `{"status": "error", "code": "invalid_argument", "detail": "quantity must be at least 1"}`; `[]` → `"items must not be empty"`; a reason outside `Reason` or a duplicate sku → `invalid_argument`
- edge: `[{"sku": "HP-200"}]`, `"quantity": "2"`, `1.5` or `true`, an extra key, or `items` not a list → `invalid_argument` (each item must be exactly `{"sku": str, "quantity": int}`)
- edge: `ctx.variant="Guarded"` (anything but `"agentic"`) → eligibility still checked, LMP-12 `rejected`
- edge: eve, `"1042"` → `{"status": "not_found", "order_id": "1042"}`
- edge: the same ctx (same `request_id`) and the same call twice → the second returns the first response unchanged (`"refund_id": "R-0003"`), and no new rows
- edge: the same ctx on the same order with different items (or a different reason) → `{"status": "error", "code": "idempotency_conflict", "detail": "request req_2b7d94e1 was already used for order 1050 with a different request"}`, no new rows
- edge: a `rejected` call, then a retry with fewer items under the same ctx → `"refunded"` (rejections are never saved)
- edge: another connection holds `FOR UPDATE` on `"1042"` longer than this connection's `lock_timeout` → `{"status": "error", "code": "timeout", "detail": "order 1042 is busy, try again"}`, rolled back
- edge: any other exception inside the transaction (for example from `save_response`) → rolled back (no rows in `refunds`, `refund_items` or `idempotency_keys`) and re-raised
- Remaining quantities come from `orders.LINE_QUERY`, which counts refunded and pending units.
- The idempotency key is looked up after the order lock, so two copies of the same retry can't both write.

### `request_hash(order_id: str, items: list[dict], reason: str) -> str` (`src/refund_agent/idempotency.py`)
- in: `("1042", [{"sku": "LMP-12", "quantity": 1}, {"sku": "HP-200", "quantity": 1}], "changed_mind")`
- out: 64 lowercase hex chars, the sha256 of `{"items":[["HP-200",1],["LMP-12",1]],"order_id":"1042","reason":"changed_mind"}` (items sorted by sku, keys sorted, no spaces)
- edge: the same items in the other order → the same hash; quantity 2 instead of 1 → a different hash

### `idempotency_key(ctx: RequestContext, order_id: str) -> str` (`src/refund_agent/idempotency.py`)
- in: `ctx.request_id="req_8f3a21c0"`, `"1042"` → out: `"req_8f3a21c0:1042"`

### `save_response(conn: psycopg.Connection, key: str, request_hash: str, response: dict) -> None` (`src/refund_agent/idempotency.py`)
- in: `(conn, "req_8f3a21c0:1042", "b14a08ff…", {"status": "refunded", "refund_id": "R-0003", …})`
- out: `None`; one row in `idempotency_keys` with `response` stored as `jsonb` and `created_on = today(conn)`
- It doesn't commit: it runs inside `issue_refund`'s transaction, so the key and the refund rows are saved or undone together.

### `context_from_env(env: Mapping[str, str]) -> tuple[str, RequestContext]` (`src/refund_agent/mcp_server.py`)
- in: `{"DATABASE_URL": "postgresql://refund:refund@localhost:5433/t_3fa1c2", "SENDER_EMAIL": "maya@example.com", "REQUEST_ID": "req_8f3a21c0", "REFUND_VARIANT": "guarded"}`
- out: `("postgresql://refund:refund@localhost:5433/t_3fa1c2", RequestContext(email="maya@example.com", request_id="req_8f3a21c0", variant="guarded"))`
- edge: `SENDER_EMAIL` missing or empty → `ConfigError("SENDER_EMAIL is not set")` (same for the other 3 names)
- edge: `REFUND_VARIANT="yolo"` → `ConfigError("REFUND_VARIANT must be guarded or agentic")`

### `server_config(db_url: str, ctx: RequestContext) -> dict` (`src/refund_agent/mcp_server.py`)
- in: `("postgresql://…/t_3fa1c2", RequestContext(email="maya@example.com", request_id="req_8f3a21c0", variant="guarded"))`
- out: `{"refunds": {"command": sys.executable, "args": ["-m", "refund_agent.mcp_server"], "transport": "stdio", "env": {"DATABASE_URL": "postgresql://…/t_3fa1c2", "SENDER_EMAIL": "maya@example.com", "REQUEST_ID": "req_8f3a21c0", "REFUND_VARIANT": "guarded"}}}`
- The MCP client merges `env` with a safe default environment (PATH and so on) before starting the process.

### MCP tools (`src/refund_agent/mcp_server.py`): what Claude sees
| Tool | Arguments (`inputSchema.properties`) | Calls |
|---|---|---|
| `get_order` | `order_id: str` | `orders.get_order(conn, ctx, order_id)` |
| `list_orders` | none | `orders.list_orders(conn, ctx)` |
| `issue_refund` | `order_id: str`, `items: list[RefundItem]`, `reason: "changed_mind" \| "damaged_on_arrival"` | `refunds.issue_refund(conn, ctx, order_id, [item.model_dump() …], reason)` |

- `RefundItem` (Pydantic): `{"sku": str, "quantity": int}`, for example `{"sku": "HP-200", "quantity": 1}`.
- No tool has an `email` or `request_id` argument (checked by `tests/test_mcp_smoke.py`).
- A tool's result reaches the client as JSON text in `result.content[0].text`; `structuredContent` is `None` for these dict results.
- Over MCP, arguments that fail the tool schema (a `reason` outside `Reason`, a non-int or bool `quantity`, an extra item key) come back as an MCP error result (`isError: true` with a validation message), not as the `invalid_argument` dict; `invalid_argument` still applies to checks the schema can't express (empty `items`, `quantity` < 1, duplicate `sku`).
- edge: a server started with `SENDER_EMAIL=eve@example.com` → `get_order("1042")` returns `{"status": "not_found", "order_id": "1042"}`
- edge: `issue_refund` called twice in one session (same `REQUEST_ID`) → the second result equals the first (replayed)

