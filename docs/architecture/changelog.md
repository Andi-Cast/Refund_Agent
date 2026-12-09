# Architecture changelog

Newest first. Only structural changes: parts added, removed or reconnected, and data shapes changed.

## 2026-12-08 · Ticket 02: policy, eligibility rules, order lookup
- **Added:** `data/policy.md`; `src/refund_agent/policy.py` (constants, `check_eligibility`, `load_policy`); `src/refund_agent/context.py` (`RequestContext`); `src/refund_agent/orders.py` (`get_order`, `list_orders`), which calls `db.today()`
- **Changed:** overview.md (new parts and rules: case-insensitive email match, lookups leave the connection idle), data-model.md (`RequestContext`, policy constants, 4 function contracts)

## 2026-12-08 · Ticket 01: Postgres in Docker, schema, seed, sandbox databases (initial architecture)
- **Added:** Postgres 17 in Docker Compose; `sql/schema.sql` (7 tables, `refund_seq`, `next_refund_id()`); `sql/seed.sql`; `src/refund_agent/seed.py` (`build_template`); `src/refund_agent/db.py` (`connect`, `create_sandbox`, `drop_sandbox`, `today`, `DatabaseUnavailable`); `tests/conftest.py` fixtures (`admin_url`, `sandbox_url`, `db`)
- **Changed:** created overview.md, data-flow.md, data-model.md
