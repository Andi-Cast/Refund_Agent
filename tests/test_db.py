import uuid
from datetime import date

import pytest
from psycopg.conninfo import conninfo_to_dict

from refund_agent.db import DatabaseUnavailable, connect, create_sandbox, drop_sandbox, today

UNREACHABLE_URL = "postgresql://refund:refund@localhost:5999/refund_dev"
LOCAL_ADMIN_URL = "postgresql://refund:refund@localhost:5433/postgres"
WRONG_PASSWORD_URL = "postgresql://refund:wrong@localhost:5433/postgres"
NO_HOST_URL = "postgresql://refund:refund@:5999/refund_dev"
NO_PORT_URL = "postgresql://refund:refund@/refund_dev?host=/nonexistent"


def test_sandbox_has_seed_data(db):
    orders = db.execute("SELECT count(*) AS n FROM orders").fetchone()
    lines = db.execute("SELECT count(*) AS n FROM order_lines").fetchone()
    refunds = db.execute("SELECT count(*) AS n FROM refunds").fetchone()

    assert orders["n"] == 11
    assert lines["n"] == 12
    assert refunds["n"] == 2


def test_today_comes_from_meta(db):
    assert today(db) == date(2026, 12, 1)


def test_sandboxes_are_isolated(admin_url, db):
    db.execute(
        "INSERT INTO refunds (order_id, status, reason, amount, request_id, created_on) "
        "VALUES ('1001', 'refunded', 'changed_mind', 35.00, 'req_t5', '2026-12-01')"
    )
    db.commit()

    name = f"t_{uuid.uuid4().hex[:6]}"
    other_url = create_sandbox(admin_url, name)
    try:
        with connect(other_url) as other:
            other_count = other.execute("SELECT count(*) AS n FROM refunds").fetchone()
    finally:
        drop_sandbox(admin_url, name)

    own_count = db.execute("SELECT count(*) AS n FROM refunds").fetchone()
    assert own_count["n"] == 3
    assert other_count["n"] == 2


def test_create_sandbox_rejects_unsafe_name():
    with pytest.raises(ValueError, match="invalid database name"):
        create_sandbox(LOCAL_ADMIN_URL, "t_bad-name;")


def test_connect_reports_unreachable_postgres():
    with pytest.raises(DatabaseUnavailable, match="localhost:5999.*docker compose up -d"):
        connect(UNREACHABLE_URL)


@pytest.mark.parametrize("url", [NO_HOST_URL, NO_PORT_URL])
def test_connect_reports_unreachable_postgres_without_host_or_port(url):
    with pytest.raises(DatabaseUnavailable, match="docker compose up -d"):
        connect(url)


def test_connect_includes_server_error(admin_url):
    with pytest.raises(DatabaseUnavailable, match="password authentication failed"):
        connect(WRONG_PASSWORD_URL)


def test_drop_sandbox_refuses_non_sandbox_name():
    with pytest.raises(ValueError, match="invalid database name"):
        drop_sandbox(UNREACHABLE_URL, "refund_dev")


def test_create_sandbox_refuses_non_sandbox_name():
    with pytest.raises(ValueError, match="invalid database name"):
        create_sandbox(UNREACHABLE_URL, "refund_dev")


def test_sandbox_url_points_at_sandbox(sandbox_url):
    assert conninfo_to_dict(sandbox_url)["dbname"].startswith("t_")
