import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.conninfo import make_conninfo

SQL_DIR = Path(__file__).resolve().parents[2] / "sql"
TEMPLATE_DB = "refund_template"
DEV_DB = "refund_dev"
DEFAULT_ADMIN_URL = "postgresql://refund:refund@localhost:5433/postgres"


def _drop(admin: psycopg.Connection, name: str) -> None:
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def build_template(admin_url: str, rebuild_dev: bool = False) -> None:
    with psycopg.connect(admin_url, autocommit=True) as admin:
        _drop(admin, TEMPLATE_DB)
        if rebuild_dev:
            _drop(admin, DEV_DB)
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEMPLATE_DB)))

    try:
        with psycopg.connect(make_conninfo(admin_url, dbname=TEMPLATE_DB)) as conn:
            with conn.transaction():
                conn.execute((SQL_DIR / "schema.sql").read_text())
                conn.execute((SQL_DIR / "seed.sql").read_text())
    except Exception:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            _drop(admin, TEMPLATE_DB)
        raise

    if rebuild_dev:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                    sql.Identifier(DEV_DB), sql.Identifier(TEMPLATE_DB)
                )
            )


def main() -> None:
    load_dotenv()
    admin_url = os.environ.get("ADMIN_DATABASE_URL", DEFAULT_ADMIN_URL)
    build_template(admin_url, rebuild_dev=True)
    print(f"Built {TEMPLATE_DB} and {DEV_DB}")


if __name__ == "__main__":
    main()
