import os
import socket
import uuid

import psycopg
import pytest
from dotenv import load_dotenv
from psycopg.conninfo import conninfo_to_dict

from refund_agent.db import connect, create_sandbox, drop_sandbox
from refund_agent.seed import build_template

load_dotenv()

ADMIN_DATABASE_URL = os.environ.get(
    "ADMIN_DATABASE_URL", "postgresql://refund:refund@localhost:5433/postgres"
)


def port_is_open(url: str) -> bool:
    info = conninfo_to_dict(url)
    address = (info.get("host", "localhost"), int(info.get("port", "5432")))
    try:
        socket.create_connection(address, timeout=2).close()
    except OSError:
        return False
    return True


@pytest.fixture(scope="session")
def admin_url():
    try:
        psycopg.connect(ADMIN_DATABASE_URL, connect_timeout=2).close()
    except psycopg.OperationalError:
        if port_is_open(ADMIN_DATABASE_URL):
            raise
        pytest.skip("Postgres not reachable: run docker compose up -d")
    build_template(ADMIN_DATABASE_URL)
    return ADMIN_DATABASE_URL


@pytest.fixture
def sandbox_url(admin_url):
    name = f"t_{uuid.uuid4().hex[:6]}"
    url = create_sandbox(admin_url, name)
    yield url
    drop_sandbox(admin_url, name)


@pytest.fixture
def db(sandbox_url: str):
    conn = connect(sandbox_url)
    yield conn
    conn.close()
