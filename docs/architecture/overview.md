# Architecture overview

A refund agent for an online store. So far it has the data layer and the policy: Postgres runs in Docker and holds orders and refunds, a seed script builds a seeded template database, every test gets its own copy of that template, the written policy and its eligibility rules live side by side, and order lookups only show a customer their own orders.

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
