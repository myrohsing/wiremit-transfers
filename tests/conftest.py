"""Shared test fixtures.

The API and SQL tests run against a REAL PostgreSQL database (not mocks), because
the constraints, the composite foreign key and the atomic UPDATE are exactly what
we want to test.

SAFETY: these tests DROP and recreate the tables. They therefore refuse to run
against any database whose name does not end in ``_test``. By default the test
database is ``<POSTGRES_DB>_test`` and is created automatically if it is missing.
Connection settings come from the same POSTGRES_* variables as the app (a local
.env file is read if present; real environment variables win).
"""

from __future__ import annotations

import itertools
import os
import pathlib
import re
from datetime import datetime
from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.rows import dict_row

from app.config import build_conninfo
from app.main import create_app

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


_load_dotenv()


def _test_db_name() -> str:
    explicit = os.environ.get("TEST_POSTGRES_DB")
    base = os.environ.get("POSTGRES_DB", "")
    name = explicit or (base if base.endswith("_test") else f"{base}_test")
    if not base and not explicit:
        pytest.exit("POSTGRES_DB is not set. Copy .env.example to .env first.", returncode=2)
    if not name.endswith("_test"):
        pytest.exit(
            f"Refusing to run: test database must end in '_test' (got '{name}').",
            returncode=2,
        )
    return name


def _ensure_database(name: str) -> None:
    """Create the test database if it does not exist yet."""
    env = dict(os.environ)
    try:
        psycopg.connect(build_conninfo({**env, "POSTGRES_DB": name})).close()
        return
    except psycopg.OperationalError:
        pass
    with psycopg.connect(build_conninfo({**env, "POSTGRES_DB": "postgres"}), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def conninfo() -> str:
    name = _test_db_name()
    _ensure_database(name)
    info = build_conninfo({**os.environ, "POSTGRES_DB": name})
    with psycopg.connect(info, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS transfers, recipients, customers CASCADE")
        conn.execute((ROOT / "schema.sql").read_text())
    return info


@pytest.fixture
def clean_db(conninfo: str):
    """A direct autocommit connection to an empty test database."""
    with psycopg.connect(conninfo, autocommit=True, row_factory=dict_row) as conn:
        conn.execute("TRUNCATE transfers, recipients, customers RESTART IDENTITY CASCADE")
        yield conn


class Factory:
    """Insert rows straight into the database (bypassing the API) for test setup."""

    _emails = itertools.count(1)

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def customer(self, name: str = "Test Customer", email: str | None = None) -> int:
        email = email or f"user{next(self._emails)}@example.com"
        row = self.conn.execute(
            "INSERT INTO customers (full_name, email) VALUES (%s, %s) RETURNING id",
            (name, email),
        ).fetchone()
        return row["id"]

    def recipient(self, customer_id: int, name: str = "Test Recipient") -> int:
        row = self.conn.execute(
            "INSERT INTO recipients (customer_id, full_name, country_code) "
            "VALUES (%s, %s, 'ZW') RETURNING id",
            (customer_id, name),
        ).fetchone()
        return row["id"]

    def transfer(
        self,
        customer_id: int,
        recipient_id: int,
        amount: str = "100.00",
        fee: str = "3.00",
        status: str = "PENDING",
        created_at: datetime | None = None,
    ) -> int:
        total = Decimal(amount) + Decimal(fee)
        row = self.conn.execute(
            "INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, status, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, COALESCE(%s, now())) RETURNING id",
            (customer_id, recipient_id, amount, fee, total, status, created_at),
        ).fetchone()
        return row["id"]

    def customer_with_recipient(self, name: str = "Test Customer") -> tuple[int, int]:
        cid = self.customer(name)
        return cid, self.recipient(cid)


@pytest.fixture
def make(clean_db) -> Factory:
    return Factory(clean_db)


@pytest.fixture(scope="session")
def _api_client(conninfo: str):
    with TestClient(create_app(conninfo)) as client:
        yield client


@pytest.fixture
def client(_api_client: TestClient, clean_db) -> TestClient:
    """The API test client, with a freshly emptied database for every test."""
    return _api_client


def load_queries() -> dict[str, str]:
    """Split queries.sql into {name: sql} using its '-- name: xyz' markers."""
    text = (ROOT / "queries.sql").read_text()
    parts = re.split(r"^-- name: (\w+)\s*$", text, flags=re.MULTILINE)
    return {parts[i]: parts[i + 1].strip() for i in range(1, len(parts), 2)}
