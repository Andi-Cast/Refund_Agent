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
