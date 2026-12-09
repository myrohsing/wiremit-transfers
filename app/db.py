"""Connection pool and SQL for the transfers service.

All SQL lives here so the HTTP layer stays thin. Every query is parameterised
(never string-formatted with user input).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

Row = dict[str, Any]

TRANSFER_COLUMNS = "id, customer_id, recipient_id, amount, fee, total, status, created_at"
STATUSES = ("PENDING", "PAID", "FAILED", "CANCELLED")


def create_pool(conninfo: str) -> ConnectionPool:
    """Create (but do not open) a pool. Rows come back as dicts."""
    return ConnectionPool(
        conninfo,
        min_size=1,
        max_size=10,
        timeout=5,
        kwargs={"row_factory": dict_row},
        open=False,
    )


def check_connection(conn: psycopg.Connection) -> None:
    conn.execute("SELECT 1")


def customer_exists(conn: psycopg.Connection, customer_id: int) -> bool:
    row = conn.execute("SELECT 1 FROM customers WHERE id = %s", (customer_id,)).fetchone()
    return row is not None


def insert_transfer(
    conn: psycopg.Connection,
    customer_id: int,
    recipient_id: int,
    amount: Decimal,
    fee: Decimal,
    total: Decimal,
    idempotency_key: str | None = None,
) -> Row | None:
    """Insert a PENDING transfer if the recipient belongs to the customer.

    One atomic statement: the ownership check and the insert cannot be separated
    by a concurrent change. Returns None when no row was inserted, which means
    either no such (recipient, customer) pair exists, or this customer already used
    ``idempotency_key`` (see get_transfer_by_key). The composite foreign key in
    schema.sql is the second line of defence.
    """
    return conn.execute(
        f"""
        INSERT INTO transfers
            (customer_id, recipient_id, amount, fee, total, status, idempotency_key)
        SELECT r.customer_id, r.id, %s::numeric, %s::numeric, %s::numeric, 'PENDING', %s
        FROM recipients r
        WHERE r.id = %s AND r.customer_id = %s
        ON CONFLICT (customer_id, idempotency_key) WHERE idempotency_key IS NOT NULL
        DO NOTHING
        RETURNING {TRANSFER_COLUMNS}
        """,
        (amount, fee, total, idempotency_key, recipient_id, customer_id),
    ).fetchone()


def get_transfer_by_key(
    conn: psycopg.Connection, customer_id: int, idempotency_key: str
) -> Row | None:
    """The transfer this customer already created with this Idempotency-Key, if any."""
    return conn.execute(
        f"SELECT {TRANSFER_COLUMNS} FROM transfers "
        "WHERE customer_id = %s AND idempotency_key = %s",
        (customer_id, idempotency_key),
    ).fetchone()


def get_transfer(conn: psycopg.Connection, transfer_id: int) -> Row | None:
    return conn.execute(
        f"SELECT {TRANSFER_COLUMNS} FROM transfers WHERE id = %s", (transfer_id,)
    ).fetchone()


def cancel_pending_transfer(conn: psycopg.Connection, transfer_id: int) -> Row | None:
    """Atomically cancel a transfer, but only if it is still PENDING.

    The status check lives in the UPDATE's WHERE clause, so two simultaneous
    cancel requests cannot both succeed: exactly one gets a row back.
    """
    return conn.execute(
        f"""
        UPDATE transfers SET status = 'CANCELLED'
        WHERE id = %s AND status = 'PENDING'
        RETURNING {TRANSFER_COLUMNS}
        """,
        (transfer_id,),
    ).fetchone()


def settle_pending_transfer(
    conn: psycopg.Connection, transfer_id: int, new_status: str
) -> Row | None:
    """Atomically move a PENDING transfer to PAID or FAILED.

    Same pattern as cancel: the "still PENDING" check is in the WHERE clause, so a
    transfer can be settled exactly once, even with simultaneous requests.
    """
    if new_status not in ("PAID", "FAILED"):
        raise ValueError("new_status must be PAID or FAILED")
    return conn.execute(
        f"""
        UPDATE transfers SET status = %s
        WHERE id = %s AND status = 'PENDING'
        RETURNING {TRANSFER_COLUMNS}
        """,
        (new_status, transfer_id),
    ).fetchone()


def list_customer_transfers(
    conn: psycopg.Connection,
    customer_id: int,
    status: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[Row]:
    """A customer's transfers, newest first (id breaks ties), optionally by status.

    ``limit`` / ``offset`` page through the list; ``limit=None`` returns everything.
    """
    sql = f"SELECT {TRANSFER_COLUMNS} FROM transfers WHERE customer_id = %s"
    params: list[Any] = [customer_id]
    if status is not None:
        sql += " AND status = %s"
        params.append(status)
    sql += " ORDER BY created_at DESC, id DESC"
    if limit is not None:
        sql += " LIMIT %s OFFSET %s"
        params += [limit, offset]
    return conn.execute(sql, params).fetchall()


def count_customer_transfers(
    conn: psycopg.Connection, customer_id: int, status: str | None = None
) -> int:
    """How many transfers match (ignoring paging); sent as the X-Total-Count header."""
    sql = "SELECT count(*) AS n FROM transfers WHERE customer_id = %s"
    params: list[Any] = [customer_id]
    if status is not None:
        sql += " AND status = %s"
        params.append(status)
    return conn.execute(sql, params).fetchone()["n"]


def insert_customer(conn: psycopg.Connection, full_name: str, email: str) -> Row | None:
    """Create a customer. Returns None if the email is already taken (case-insensitive).

    ``ON CONFLICT DO NOTHING`` covers the unique index on ``lower(email)``, so two
    simultaneous sign-ups with the same email cannot both succeed.
    """
    return conn.execute(
        """
        INSERT INTO customers (full_name, email) VALUES (%s, %s)
        ON CONFLICT DO NOTHING
        RETURNING id, full_name, email
        """,
        (full_name, email),
    ).fetchone()


def insert_recipient(
    conn: psycopg.Connection,
    customer_id: int,
    full_name: str,
    phone: str | None,
    country_code: str,
) -> Row | None:
    """Save a recipient for a customer. Returns None if the customer does not exist."""
    return conn.execute(
        """
        INSERT INTO recipients (customer_id, full_name, phone, country_code)
        SELECT c.id, %s, %s, %s FROM customers c WHERE c.id = %s
        RETURNING id, customer_id, full_name, phone, country_code
        """,
        (full_name, phone, country_code, customer_id),
    ).fetchone()


def list_customers(conn: psycopg.Connection, limit: int = 500) -> list[Row]:
    """All customers (capped), for the demo page's picker."""
    return conn.execute(
        "SELECT id, full_name, email FROM customers ORDER BY id LIMIT %s", (limit,)
    ).fetchall()


def list_recipients(conn: psycopg.Connection, customer_id: int) -> list[Row]:
    """The saved recipients of one customer."""
    return conn.execute(
        """
        SELECT id, customer_id, full_name, phone, country_code
        FROM recipients WHERE customer_id = %s ORDER BY full_name, id
        """,
        (customer_id,),
    ).fetchall()
