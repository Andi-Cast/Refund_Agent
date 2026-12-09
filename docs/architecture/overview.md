# Architecture overview

A refund agent for an online store. So far it has the data layer: Postgres runs in Docker and holds orders and refunds, a seed script builds a seeded template database, and every test gets its own copy of that template.

```mermaid
flowchart LR
  subgraph sqlfiles["SQL (sql/)"]
    schema["schema.sql"]
    seedsql["seed.sql"]
  end
  subgraph app["Package (src/refund_agent)"]
    seed["seed.py"]
    db["db.py"]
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
```

| Part | Path | Job |
|---|---|---|
| Schema | `sql/schema.sql` | Tables, the refund id sequence and function, and the database's own checks |
| Seed data | `sql/seed.sql` | 6 customers, 11 orders, 12 order lines, 2 existing refunds, and today = 2026-12-01 |
| Seed script | `src/refund_agent/seed.py` | Builds `refund_template` from the SQL files, and with `python -m refund_agent.seed` it also rebuilds `refund_dev` |
| Database helpers | `src/refund_agent/db.py` | Connects with dict rows and a lock timeout, creates and drops sandbox databases, and reads "today" |
| Test fixtures | `tests/conftest.py` | Builds the template once per run and gives each test a fresh sandbox and connection |
| Postgres | `docker-compose.yml` | `postgres:17` on host port 5433, user and password `refund` |

## Rules the database enforces itself
- Money is `numeric(10,2)`, never a float, and can't be negative.
- A refund item must be a SKU that is on the refund's own order (two composite foreign keys).
- Refund ids come from `next_refund_id()`: `R-0003`, …, `R-9999`, `R-10000`. Ids can have gaps, because Postgres sequences can skip numbers.
- Tests only ever rebuild `refund_template`. Only the seed command recreates `refund_dev`.
