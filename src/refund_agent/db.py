import re
from datetime import date

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

SANDBOX_NAME = re.compile(r"t_[a-z0-9_]+")


class DatabaseUnavailable(Exception):
    pass


def connect(url: str, lock_timeout_ms: int = 5000) -> psycopg.Connection:
    try:
        conn = psycopg.connect(url, row_factory=dict_row, connect_timeout=2)
    except psycopg.OperationalError as e:
        info = conninfo_to_dict(url)
        host = info.get("host", "localhost")
        port = info.get("port", "5432")
        reason = " ".join(str(e).split())
        raise DatabaseUnavailable(
            f"can't reach Postgres at {host}:{port} ({reason}). Run: docker compose up -d"
        ) from e
    conn.execute(f"SET lock_timeout = '{lock_timeout_ms}ms'")
    conn.commit()
    return conn


def create_sandbox(admin_url: str, name: str) -> str:
    if not SANDBOX_NAME.fullmatch(name):
        raise ValueError("invalid database name")
    try:
        with connect(admin_url) as admin_conn:
            admin_conn.autocommit = True
            query = sql.SQL("CREATE DATABASE {} TEMPLATE refund_template").format(
                sql.Identifier(name)
            )
            admin_conn.execute(query)
    except psycopg.errors.DuplicateDatabase as e:
        raise ValueError(f"database {name} already exists") from e
    return make_conninfo(admin_url, dbname=name)


def drop_sandbox(admin_url: str, name: str) -> None:
    if not SANDBOX_NAME.fullmatch(name):
        raise ValueError("invalid database name")
    with connect(admin_url) as admin_conn:
        admin_conn.autocommit = True
        query = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        admin_conn.execute(query)


def today(conn: psycopg.Connection) -> date:
    result = conn.execute("SELECT value FROM meta WHERE key = 'today'").fetchone()
    if result is None:
        raise ValueError("No 'today' value found in meta table")
    return date.fromisoformat(result["value"])
