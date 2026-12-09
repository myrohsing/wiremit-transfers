"""Database-level tests: schema constraints, sample data, and queries.sql."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest

from tests.conftest import ROOT, load_queries


def now() -> datetime:
    return datetime.now(UTC)


def insert_transfer(conn, cid, rid, amount="100.00", fee="3.00", total="103.00", status="PENDING"):
    conn.execute(
        "INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, status) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (cid, rid, amount, fee, total, status),
    )


# -------------------------------------------------------------- schema constraints


def test_defaults_status_pending_and_created_at(make):
    cid, rid = make.customer_with_recipient()
    insert_transfer(make.conn, cid, rid)
    row = make.conn.execute("SELECT status, created_at FROM transfers").fetchone()
    assert row["status"] == "PENDING" and row["created_at"] is not None


@pytest.mark.parametrize("status", ["PENDING", "PAID", "FAILED", "CANCELLED"])
def test_each_valid_status_is_accepted(make, status):
    cid, rid = make.customer_with_recipient()
    insert_transfer(make.conn, cid, rid, status=status)


@pytest.mark.parametrize("status", ["REFUNDED", "paid", "", "Pending"])
def test_invalid_status_is_rejected(make, status):
    cid, rid = make.customer_with_recipient()
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_transfer(make.conn, cid, rid, status=status)


@pytest.mark.parametrize("amount", ["9.99", "1000.01", "0.00", "-10.00"])
def test_amount_outside_10_to_1000_is_rejected(make, amount):
    cid, rid = make.customer_with_recipient()
    total = str(Decimal(amount) + Decimal("2.00"))
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_transfer(make.conn, cid, rid, amount=amount, fee="2.00", total=total)


def test_total_must_equal_amount_plus_fee(make):
    cid, rid = make.customer_with_recipient()
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_transfer(make.conn, cid, rid, amount="100.00", fee="3.00", total="104.00")


def test_fee_below_the_minimum_is_rejected(make):
    cid, rid = make.customer_with_recipient()
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_transfer(make.conn, cid, rid, amount="10.00", fee="1.99", total="11.99")


def test_recipient_of_another_customer_is_rejected_by_the_database(make):
    alice, _ = make.customer_with_recipient("Alice")
    _, bobs_recipient = make.customer_with_recipient("Bob")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert_transfer(make.conn, alice, bobs_recipient)


def test_unknown_customer_or_recipient_is_rejected(make):
    cid, rid = make.customer_with_recipient()
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert_transfer(make.conn, 9999, rid)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert_transfer(make.conn, cid, 9999)


def test_a_recipient_needs_an_existing_customer(make):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        make.recipient(9999)


def test_customer_with_transfers_cannot_be_deleted(make):
    cid, rid = make.customer_with_recipient()
    insert_transfer(make.conn, cid, rid)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        make.conn.execute("DELETE FROM customers WHERE id = %s", (cid,))


def test_email_is_unique_ignoring_case(make):
    make.customer(email="Same@Example.com")
    with pytest.raises(psycopg.errors.UniqueViolation):
        make.customer(email="same@example.COM")


@pytest.mark.parametrize("name", ["", "   "])
def test_blank_names_are_rejected(make, name):
    with pytest.raises(psycopg.errors.CheckViolation):
        make.customer(name=name)


def test_country_code_must_be_two_capital_letters(make):
    cid = make.customer()
    with pytest.raises(psycopg.errors.CheckViolation):
        make.conn.execute(
            "INSERT INTO recipients (customer_id, full_name, country_code) VALUES (%s, 'X', 'zw')",
            (cid,),
        )


# ------------------------------------------------------------------- sample data


def test_sample_data_loads_and_meets_the_brief(make):
    make.conn.execute((ROOT / "sample_data.sql").read_text())
    def count(table):
        return make.conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]

    assert count("customers") >= 3
    assert count("recipients") >= 4
    assert count("transfers") >= 10
    statuses = {r["status"] for r in make.conn.execute("SELECT DISTINCT status FROM transfers")}
    assert statuses == {"PENDING", "PAID", "FAILED", "CANCELLED"}
    dates = make.conn.execute("SELECT count(DISTINCT created_at::date) AS n FROM transfers").fetchone()["n"]
    assert dates > 1


def test_sample_data_leaves_identity_sequences_usable(make):
    make.conn.execute((ROOT / "sample_data.sql").read_text())
    cid = make.customer()  # would fail with a duplicate key if setval() were missing
    rid = make.recipient(cid)
    insert_transfer(make.conn, cid, rid)


def test_sample_data_queries_run_and_return_rows(make):
    make.conn.execute((ROOT / "sample_data.sql").read_text())
    for name, query in load_queries().items():
        assert make.conn.execute(query).fetchall(), f"{name} returned nothing on sample data"


# ------------------------------------------------------------------ queries.sql


def test_all_three_queries_are_present():
    assert list(load_queries()) == [
        "a_pending_transfers_older_than_1_hour",
        "b_monthly_totals_per_customer",
        "c_customers_with_no_transfers",
    ]


def test_query_a_pending_older_than_one_hour(make):
    cid = make.customer("Alice Sender")
    rid = make.recipient(cid, "Bob Receiver")
    old = make.transfer(cid, rid, status="PENDING", created_at=now() - timedelta(hours=2))
    older = make.transfer(cid, rid, status="PENDING", created_at=now() - timedelta(days=1))
    make.transfer(cid, rid, status="PENDING", created_at=now() - timedelta(minutes=10))  # too recent
    make.transfer(cid, rid, status="PAID", created_at=now() - timedelta(hours=5))        # not pending
    make.transfer(cid, rid, status="CANCELLED", created_at=now() - timedelta(hours=5))   # not pending

    rows = make.conn.execute(load_queries()["a_pending_transfers_older_than_1_hour"]).fetchall()
    assert [r["transfer_id"] for r in rows] == [older, old]  # oldest first
    assert rows[0]["customer_name"] == "Alice Sender"
    assert rows[0]["recipient_name"] == "Bob Receiver"


def test_query_b_monthly_totals_per_customer(make):
    month_start = make.conn.execute("SELECT date_trunc('month', now()) AS m").fetchone()["m"]
    last_month = month_start - timedelta(days=5)

    small, small_r = make.customer_with_recipient("Small Sender")
    big, big_r = make.customer_with_recipient("Big Sender")
    lapsed, lapsed_r = make.customer_with_recipient("Last Month Only")
    make.customer_with_recipient("Never Sent")

    # Small: counts PAID + PENDING this month = 150.00 / 5.00 fees. Ignored: FAILED, last month.
    make.transfer(small, small_r, "100.00", "3.00", "PAID", month_start)
    make.transfer(small, small_r, "50.00", "2.00", "PENDING", month_start)
    make.transfer(small, small_r, "500.00", "15.00", "FAILED", month_start)
    make.transfer(small, small_r, "1000.00", "30.00", "PAID", last_month)
    # Big: 1000.00 / 30.00. Ignored: CANCELLED.
    make.transfer(big, big_r, "1000.00", "30.00", "PAID", month_start)
    make.transfer(big, big_r, "200.00", "6.00", "CANCELLED", month_start)
    # Lapsed: nothing this month.
    make.transfer(lapsed, lapsed_r, "300.00", "9.00", "PAID", last_month)

    rows = make.conn.execute(load_queries()["b_monthly_totals_per_customer"]).fetchall()
    assert [r["customer_name"] for r in rows] == ["Big Sender", "Small Sender"]  # highest first
    assert (rows[0]["total_amount"], rows[0]["total_fees"], rows[0]["transfer_count"]) == (
        Decimal("1000.00"), Decimal("30.00"), 1)
    assert (rows[1]["total_amount"], rows[1]["total_fees"], rows[1]["transfer_count"]) == (
        Decimal("150.00"), Decimal("5.00"), 2)


def test_query_c_customers_who_never_sent_a_transfer(make):
    sender, sender_r = make.customer_with_recipient("Sender")
    cancelled_only, cancelled_r = make.customer_with_recipient("Cancelled Only")
    saved_recipient_only, _ = make.customer_with_recipient("Saved A Recipient")
    brand_new = make.customer("Brand New")
    make.transfer(sender, sender_r, status="PAID")
    make.transfer(cancelled_only, cancelled_r, status="CANCELLED")  # still counts as having sent one

    rows = make.conn.execute(load_queries()["c_customers_with_no_transfers"]).fetchall()
    assert [r["id"] for r in rows] == [saved_recipient_only, brand_new]
    assert [r["full_name"] for r in rows] == ["Saved A Recipient", "Brand New"]
