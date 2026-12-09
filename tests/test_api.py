"""API tests: every endpoint, success and failure paths, against a real Postgres."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import db as dbmod
from app.main import create_app


def now() -> datetime:
    return datetime.now(timezone.utc)


def post_transfer(client: TestClient, **body):
    return client.post("/transfers", json=body)


# --------------------------------------------------------------------------- health


def test_health_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_health_reports_error_when_database_is_unreachable(conninfo):
    # Port 9 (discard) has nothing listening, so the connection is refused.
    broken = conninfo + " port=9 host=127.0.0.1"
    with TestClient(create_app(broken)) as client:
        r = client.get("/health")
    assert r.status_code == 503
    assert r.json()["error"] == "database_unavailable"


# ------------------------------------------------------------------ POST /transfers


def test_create_transfer_success(client, make):
    cid, rid = make.customer_with_recipient()
    r = post_transfer(client, customerId=cid, recipientId=rid, amount=100)
    assert r.status_code == 201
    body = r.json()
    assert body["customerId"] == cid and body["recipientId"] == rid
    assert body["amount"] == 100 and body["fee"] == 3 and body["total"] == 103
    assert body["status"] == "PENDING"
    assert datetime.fromisoformat(body["createdAt"]).tzinfo is not None
    assert r.headers["location"] == f"/transfers/{body['id']}"

    saved = make.conn.execute("SELECT * FROM transfers WHERE id = %s", (body["id"],)).fetchone()
    assert (saved["status"], float(saved["total"])) == ("PENDING", 103.0)


@pytest.mark.parametrize(
    "amount, fee, total",
    [(10, 2.00, 12.00), (50, 2.00, 52.00), (66.67, 2.00, 68.67), (100, 3.00, 103.00),
     (75.50, 2.27, 77.77), (83.50, 2.51, 86.01), (1000, 30.00, 1030.00)],
)
def test_fee_and_total_are_calculated_by_the_server(client, make, amount, fee, total):
    cid, rid = make.customer_with_recipient()
    r = post_transfer(client, customerId=cid, recipientId=rid, amount=amount)
    assert r.status_code == 201
    assert (r.json()["fee"], r.json()["total"]) == (fee, total)


def test_client_supplied_fee_and_status_are_ignored(client, make):
    cid, rid = make.customer_with_recipient()
    r = post_transfer(client, customerId=cid, recipientId=rid, amount=100, fee=0, total=1, status="PAID")
    assert r.status_code == 201
    assert (r.json()["fee"], r.json()["total"], r.json()["status"]) == (3, 103, "PENDING")


def test_amount_may_be_sent_as_a_string(client, make):
    cid, rid = make.customer_with_recipient()
    r = post_transfer(client, customerId=cid, recipientId=rid, amount="250.00")
    assert r.status_code == 201 and r.json()["fee"] == 7.5


@pytest.mark.parametrize("amount", [10, 1000])
def test_amount_limits_are_inclusive(client, make, amount):
    cid, rid = make.customer_with_recipient()
    assert post_transfer(client, customerId=cid, recipientId=rid, amount=amount).status_code == 201


@pytest.mark.parametrize("amount", [9.99, 1000.01, 0, -50, 5, 100000])
def test_amount_outside_range_is_rejected(client, make, amount):
    cid, rid = make.customer_with_recipient()
    r = post_transfer(client, customerId=cid, recipientId=rid, amount=amount)
    assert r.status_code == 400
    assert "amount must be between 10.00 and 1000.00" in r.json()["message"]


@pytest.mark.parametrize(
    "override, message",
    [
        ({"amount": None}, "amount must be a number"),
        ({"amount": True}, "amount must be a number"),
        ({"amount": "abc"}, "amount must be a number"),
        ({"amount": "NaN"}, "amount must be a finite number"),
        ({"amount": 10.001}, "amount must have at most 2 decimal places"),
        ({"amount": 1e100}, "amount is too large"),
        ({"customerId": "1"}, "customerId must be a whole number"),
        ({"customerId": 1.5}, "customerId must be a whole number"),
        ({"customerId": True}, "customerId must be a whole number"),
        ({"customerId": 0}, "customerId must be a whole number between 1 and"),
        ({"recipientId": -3}, "recipientId must be a whole number between 1 and"),
        ({"recipientId": 10**30}, "recipientId must be a whole number between 1 and"),
    ],
)
def test_invalid_field_values_give_a_clear_400(client, make, override, message):
    cid, rid = make.customer_with_recipient()
    body = {"customerId": cid, "recipientId": rid, "amount": 100, **override}
    r = post_transfer(client, **body)
    assert r.status_code == 400
    assert message in r.json()["message"]
    assert r.json()["error"] == "invalid_request"
    assert make.conn.execute("SELECT count(*) AS n FROM transfers").fetchone()["n"] == 0


@pytest.mark.parametrize("missing", ["customerId", "recipientId", "amount"])
def test_missing_fields_are_named(client, make, missing):
    cid, rid = make.customer_with_recipient()
    body = {"customerId": cid, "recipientId": rid, "amount": 100}
    del body[missing]
    r = post_transfer(client, **body)
    assert r.status_code == 400
    assert f"{missing} is required" in r.json()["message"]


def test_all_problems_are_reported_together(client):
    r = post_transfer(client, customerId="x", amount=5)
    assert r.status_code == 400
    assert len(r.json()["details"]) == 3  # customerId type, recipientId missing, amount range


def test_malformed_json_and_wrong_body_shapes(client):
    r = client.post("/transfers", content="{not json", headers={"content-type": "application/json"})
    assert r.status_code == 400 and "not valid JSON" in r.json()["message"]
    assert client.post("/transfers", json=[1, 2]).status_code == 400
    assert client.post("/transfers").status_code == 400


def test_unknown_customer_is_rejected(client, make):
    _, rid = make.customer_with_recipient()
    r = post_transfer(client, customerId=9999, recipientId=rid, amount=100)
    assert r.status_code == 400
    assert "customerId 9999 does not exist" in r.json()["message"]


def test_recipient_must_belong_to_the_customer(client, make):
    alice, _ = make.customer_with_recipient("Alice")
    _, bobs_recipient = make.customer_with_recipient("Bob")
    r = post_transfer(client, customerId=alice, recipientId=bobs_recipient, amount=100)
    assert r.status_code == 400
    assert "not a saved recipient of customer" in r.json()["message"]
    assert make.conn.execute("SELECT count(*) AS n FROM transfers").fetchone()["n"] == 0


def test_unknown_recipient_gets_the_same_message_as_someone_elses(client, make):
    # Same wording either way so one customer cannot probe for another's recipient ids.
    cid, _ = make.customer_with_recipient()
    r = post_transfer(client, customerId=cid, recipientId=9999, amount=100)
    assert r.status_code == 400
    assert "not a saved recipient of customer" in r.json()["message"]


# ------------------------------------------------------------ GET /transfers/{id}


def test_get_transfer(client, make):
    cid, rid = make.customer_with_recipient()
    tid = make.transfer(cid, rid, amount="500.00", fee="15.00", status="PAID")
    r = client.get(f"/transfers/{tid}")
    assert r.status_code == 200
    assert r.json() | {"createdAt": None} == {
        "id": tid, "customerId": cid, "recipientId": rid, "amount": 500, "fee": 15,
        "total": 515, "status": "PAID", "createdAt": None,
    }


def test_get_unknown_transfer_is_404(client):
    r = client.get("/transfers/424242")
    assert r.status_code == 404
    assert r.json() == {"error": "not_found", "message": "transfer 424242 not found"}


@pytest.mark.parametrize("bad_id", ["abc", "0", "-1", "1.5", "99999999999999999999"])
def test_get_transfer_with_a_bad_id_is_400_not_500(client, bad_id):
    assert client.get(f"/transfers/{bad_id}").status_code == 400


# ------------------------------------------------------ PATCH /transfers/{id}/cancel


def test_cancel_pending_transfer(client, make):
    cid, rid = make.customer_with_recipient()
    tid = make.transfer(cid, rid)
    r = client.patch(f"/transfers/{tid}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert client.get(f"/transfers/{tid}").json()["status"] == "CANCELLED"


def test_cancelling_twice_is_a_conflict(client, make):
    cid, rid = make.customer_with_recipient()
    tid = make.transfer(cid, rid)
    assert client.patch(f"/transfers/{tid}/cancel").status_code == 200
    r = client.patch(f"/transfers/{tid}/cancel")
    assert r.status_code == 409
    assert "is CANCELLED" in r.json()["message"]


@pytest.mark.parametrize("status", ["PAID", "FAILED", "CANCELLED"])
def test_only_pending_transfers_can_be_cancelled(client, make, status):
    cid, rid = make.customer_with_recipient()
    tid = make.transfer(cid, rid, status=status)
    r = client.patch(f"/transfers/{tid}/cancel")
    assert r.status_code == 409
    assert f"is {status}" in r.json()["message"]
    assert client.get(f"/transfers/{tid}").json()["status"] == status  # untouched


def test_cancel_unknown_transfer_is_404(client):
    assert client.patch("/transfers/424242/cancel").status_code == 404


def test_cancel_with_a_bad_id_is_400(client):
    assert client.patch("/transfers/abc/cancel").status_code == 400


def test_simultaneous_cancels_only_one_succeeds(conninfo, make):
    cid, rid = make.customer_with_recipient()
    tid = make.transfer(cid, rid)
    pool = dbmod.create_pool(conninfo)
    pool.open(wait=True)

    def attempt(_):
        with pool.connection() as conn:
            return dbmod.cancel_pending_transfer(conn, tid) is not None

    try:
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(attempt, range(8)))
    finally:
        pool.close()
    assert results.count(True) == 1


# -------------------------------------------------- GET /customers/{id}/transfers


def test_list_is_newest_first(client, make):
    cid, rid = make.customer_with_recipient()
    oldest = make.transfer(cid, rid, created_at=now() - timedelta(days=3))
    newest = make.transfer(cid, rid, created_at=now() - timedelta(minutes=1))
    middle = make.transfer(cid, rid, created_at=now() - timedelta(days=1))
    r = client.get(f"/customers/{cid}/transfers")
    assert r.status_code == 200
    assert [t["id"] for t in r.json()] == [newest, middle, oldest]


def test_list_only_contains_that_customers_transfers(client, make):
    a, ra = make.customer_with_recipient("A")
    b, rb = make.customer_with_recipient("B")
    mine = make.transfer(a, ra)
    make.transfer(b, rb)
    assert [t["id"] for t in client.get(f"/customers/{a}/transfers").json()] == [mine]


def test_list_status_filter(client, make):
    cid, rid = make.customer_with_recipient()
    pending = make.transfer(cid, rid, status="PENDING")
    paid = make.transfer(cid, rid, status="PAID")
    make.transfer(cid, rid, status="FAILED")
    ids = lambda q: [t["id"] for t in client.get(f"/customers/{cid}/transfers{q}").json()]
    assert ids("?status=PENDING") == [pending]
    assert ids("?status=PAID") == [paid]
    assert ids("?status=paid") == [paid]  # case-insensitive
    assert ids("?status=CANCELLED") == []
    assert len(ids("")) == 3


def test_list_rejects_an_invalid_status(client, make):
    cid, _ = make.customer_with_recipient()
    r = client.get(f"/customers/{cid}/transfers?status=REFUNDED")
    assert r.status_code == 400
    assert "status must be one of PENDING, PAID, FAILED, CANCELLED" in r.json()["message"]


def test_customer_with_no_transfers_gets_an_empty_list(client, make):
    cid, _ = make.customer_with_recipient()
    r = client.get(f"/customers/{cid}/transfers")
    assert r.status_code == 200 and r.json() == []


def test_list_for_unknown_customer_is_404(client):
    assert client.get("/customers/9999/transfers").status_code == 404


def test_list_with_a_bad_customer_id_is_400(client):
    assert client.get("/customers/abc/transfers").status_code == 400


# ------------------------------------------------------------------- misc


def test_unknown_route_uses_the_same_error_shape(client):
    r = client.get("/nope")
    assert r.status_code == 404
    assert set(r.json()) == {"error", "message"}


# ------------------------------------------------ GET /customers, /recipients


def test_list_customers(client, make):
    a = make.customer("Alice A", "alice@example.com")
    b = make.customer("Bob B", "bob@example.com")
    r = client.get("/customers")
    assert r.status_code == 200
    assert r.json() == [
        {"id": a, "fullName": "Alice A", "email": "alice@example.com"},
        {"id": b, "fullName": "Bob B", "email": "bob@example.com"},
    ]


def test_list_customers_when_there_are_none(client):
    assert client.get("/customers").json() == []


def test_list_recipients_only_returns_that_customers(client, make):
    alice, bob = make.customer("Alice"), make.customer("Bob")
    zed = make.recipient(alice, "Zed")
    amy = make.recipient(alice, "Amy")
    make.recipient(bob, "Not Alices")
    r = client.get(f"/customers/{alice}/recipients")
    assert r.status_code == 200
    assert [x["fullName"] for x in r.json()] == ["Amy", "Zed"]  # sorted by name
    assert {x["id"] for x in r.json()} == {zed, amy}
    assert r.json()[0] == {
        "id": amy, "customerId": alice, "fullName": "Amy", "phone": None, "countryCode": "ZW",
    }


def test_list_recipients_empty_for_a_customer_with_none(client, make):
    assert client.get(f"/customers/{make.customer()}/recipients").json() == []


def test_list_recipients_unknown_customer_is_404(client):
    assert client.get("/customers/9999/recipients").status_code == 404


def test_list_recipients_bad_id_is_400(client):
    assert client.get("/customers/abc/recipients").status_code == 400


# ------------------------------------------------------------- the web page


def test_home_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "Wiremit" in r.text


@pytest.mark.parametrize(
    "path, content_type",
    [
        ("/static/styles.css", "text/css"),
        ("/static/app.js", "javascript"),
        ("/static/guilloche.js", "javascript"),
        ("/static/fonts/bodoni-moda.woff2", "font/woff2"),
        ("/static/fonts/hanken-grotesk.woff2", "font/woff2"),
    ],
)
def test_page_assets_are_served(client, path, content_type):
    r = client.get(path)
    assert r.status_code == 200
    assert content_type in r.headers["content-type"]


def test_the_page_does_not_hide_the_api_docs(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


# ------------------------------------------------- PATCH /transfers/{id}/status


@pytest.mark.parametrize("new_status", ["PAID", "FAILED"])
def test_status_moves_pending_to_paid_or_failed(client, make, new_status):
    cid, rid = make.customer_with_recipient()
    tid = make.transfer(cid, rid)
    r = client.patch(f"/transfers/{tid}/status", json={"status": new_status})
    assert r.status_code == 200
    assert r.json()["status"] == new_status
    saved = make.conn.execute("SELECT status FROM transfers WHERE id = %s", (tid,)).fetchone()
    assert saved["status"] == new_status


@pytest.mark.parametrize("start", ["PAID", "FAILED", "CANCELLED"])
def test_status_rejects_a_transfer_that_is_not_pending(client, make, start):
    cid, rid = make.customer_with_recipient()
    tid = make.transfer(cid, rid, status=start)
    r = client.patch(f"/transfers/{tid}/status", json={"status": "PAID"})
    assert r.status_code == 409
    assert r.json()["error"] == "conflict"
    assert start in r.json()["message"]


def test_status_cannot_be_applied_twice(client, make):
    cid, rid = make.customer_with_recipient()
    tid = make.transfer(cid, rid)
    assert client.patch(f"/transfers/{tid}/status", json={"status": "PAID"}).status_code == 200
    assert client.patch(f"/transfers/{tid}/status", json={"status": "FAILED"}).status_code == 409


def test_status_unknown_transfer_is_404(client):
    r = client.patch("/transfers/999/status", json={"status": "PAID"})
    assert r.status_code == 404


@pytest.mark.parametrize("body", [{"status": "PENDING"}, {"status": "CANCELLED"}, {"status": "paid"}, {}, {"status": 1}])
def test_status_rejects_bad_values(client, make, body):
    cid, rid = make.customer_with_recipient()
    tid = make.transfer(cid, rid)
    r = client.patch(f"/transfers/{tid}/status", json=body)
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_request"


# --------------------------------------------------------------- POST /customers


def test_create_customer(client):
    r = client.post("/customers", json={"fullName": "  Tendai   Moyo ", "email": " tendai@example.com "})
    assert r.status_code == 201
    body = r.json()
    assert body["fullName"] == "Tendai Moyo" and body["email"] == "tendai@example.com"
    assert r.headers["location"] == f"/customers/{body['id']}"
    assert body in client.get("/customers").json()


def test_create_customer_duplicate_email_is_409_ignoring_case(client):
    assert client.post("/customers", json={"fullName": "A", "email": "a@example.com"}).status_code == 201
    r = client.post("/customers", json={"fullName": "B", "email": "A@Example.com"})
    assert r.status_code == 409
    assert r.json()["error"] == "conflict"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"fullName": "A"},
        {"email": "a@example.com"},
        {"fullName": "   ", "email": "a@example.com"},
        {"fullName": "A", "email": "not-an-email"},
        {"fullName": "A", "email": "a@b"},
        {"fullName": "A" * 201, "email": "a@example.com"},
        {"fullName": 5, "email": "a@example.com"},
        {"fullName": "A", "email": None},
    ],
)
def test_create_customer_rejects_bad_input(client, body):
    r = client.post("/customers", json=body)
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_request"


# ------------------------------------------------ POST /customers/{id}/recipients


def test_create_recipient(client, make):
    cid = make.customer()
    r = client.post(
        f"/customers/{cid}/recipients",
        json={"fullName": "Rudo Chari", "phone": "+263 77 123 4567", "countryCode": "zw"},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["customerId"] == cid and body["countryCode"] == "ZW"
    assert body in client.get(f"/customers/{cid}/recipients").json()


def test_create_recipient_without_phone(client, make):
    cid = make.customer()
    r = client.post(f"/customers/{cid}/recipients", json={"fullName": "Rudo", "countryCode": "ZA"})
    assert r.status_code == 201 and r.json()["phone"] is None


def test_new_recipient_can_receive_a_transfer(client, make):
    cid = make.customer()
    rid = client.post(
        f"/customers/{cid}/recipients", json={"fullName": "Rudo", "countryCode": "ZW"}
    ).json()["id"]
    r = post_transfer(client, customerId=cid, recipientId=rid, amount=50)
    assert r.status_code == 201


def test_create_recipient_unknown_customer_is_404(client):
    r = client.post("/customers/999/recipients", json={"fullName": "Rudo", "countryCode": "ZW"})
    assert r.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"countryCode": "ZW"},
        {"fullName": "Rudo"},
        {"fullName": "Rudo", "countryCode": "ZWE"},
        {"fullName": "Rudo", "countryCode": "1A"},
        {"fullName": "Rudo", "countryCode": "ZW", "phone": "abc"},
        {"fullName": "Rudo", "countryCode": "ZW", "phone": 12345678},
        {"fullName": " ", "countryCode": "ZW"},
    ],
)
def test_create_recipient_rejects_bad_input(client, make, body):
    cid = make.customer()
    r = client.post(f"/customers/{cid}/recipients", json=body)
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_request"


# -------------------------------------------------------------------- pagination


def _five_transfers(make):
    cid, rid = make.customer_with_recipient()
    base = now() - timedelta(days=1)
    ids = [make.transfer(cid, rid, created_at=base + timedelta(minutes=i)) for i in range(5)]
    return cid, list(reversed(ids))  # newest first


def test_transfers_are_paged_with_limit_and_offset(client, make):
    cid, newest_first = _five_transfers(make)
    page1 = client.get(f"/customers/{cid}/transfers?limit=2&offset=0")
    page2 = client.get(f"/customers/{cid}/transfers?limit=2&offset=2")
    page3 = client.get(f"/customers/{cid}/transfers?limit=2&offset=4")
    assert [t["id"] for t in page1.json()] == newest_first[0:2]
    assert [t["id"] for t in page2.json()] == newest_first[2:4]
    assert [t["id"] for t in page3.json()] == newest_first[4:5]
    assert page1.headers["x-total-count"] == "5"


def test_total_count_respects_the_status_filter(client, make):
    cid, rid = make.customer_with_recipient()
    make.transfer(cid, rid, status="PAID")
    make.transfer(cid, rid, status="PAID")
    make.transfer(cid, rid, status="PENDING")
    r = client.get(f"/customers/{cid}/transfers?status=paid&limit=1")
    assert len(r.json()) == 1 and r.headers["x-total-count"] == "2"


def test_default_page_size_is_50(client, make):
    cid, rid = make.customer_with_recipient()
    for _ in range(52):
        make.transfer(cid, rid)
    r = client.get(f"/customers/{cid}/transfers")
    assert len(r.json()) == 50 and r.headers["x-total-count"] == "52"


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "limit=abc", "offset=-1", "offset=1.5"])
def test_paging_rejects_bad_values(client, make, query):
    cid = make.customer()
    r = client.get(f"/customers/{cid}/transfers?{query}")
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_request"


# ------------------------------------------------------------------ idempotency


def _count(make) -> int:
    return make.conn.execute("SELECT count(*) AS n FROM transfers").fetchone()["n"]


def test_same_idempotency_key_returns_the_original_transfer(client, make):
    cid, rid = make.customer_with_recipient()
    body = {"customerId": cid, "recipientId": rid, "amount": 100}
    first = client.post("/transfers", json=body, headers={"Idempotency-Key": "abc-1"})
    second = client.post("/transfers", json=body, headers={"Idempotency-Key": "abc-1"})
    assert first.status_code == 201 and second.status_code == 200
    assert second.json() == first.json()
    assert second.headers["location"] == first.headers["location"]
    assert _count(make) == 1


def test_idempotency_key_reused_with_different_request_is_409(client, make):
    cid, rid = make.customer_with_recipient()
    h = {"Idempotency-Key": "k"}
    assert client.post("/transfers", json={"customerId": cid, "recipientId": rid, "amount": 100}, headers=h).status_code == 201
    r = client.post("/transfers", json={"customerId": cid, "recipientId": rid, "amount": 200}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "idempotency_conflict"
    assert _count(make) == 1


def test_different_keys_and_no_key_create_separate_transfers(client, make):
    cid, rid = make.customer_with_recipient()
    body = {"customerId": cid, "recipientId": rid, "amount": 100}
    client.post("/transfers", json=body, headers={"Idempotency-Key": "a"})
    client.post("/transfers", json=body, headers={"Idempotency-Key": "b"})
    client.post("/transfers", json=body)
    client.post("/transfers", json=body)
    assert _count(make) == 4


def test_same_key_from_two_customers_is_independent(client, make):
    c1, r1 = make.customer_with_recipient()
    c2, r2 = make.customer_with_recipient()
    h = {"Idempotency-Key": "shared"}
    assert client.post("/transfers", json={"customerId": c1, "recipientId": r1, "amount": 50}, headers=h).status_code == 201
    assert client.post("/transfers", json={"customerId": c2, "recipientId": r2, "amount": 50}, headers=h).status_code == 201


def test_idempotency_key_does_not_hide_ownership_errors(client, make):
    c1, _ = make.customer_with_recipient()
    _, r2 = make.customer_with_recipient()
    r = client.post(
        "/transfers",
        json={"customerId": c1, "recipientId": r2, "amount": 50},
        headers={"Idempotency-Key": "x"},
    )
    assert r.status_code == 400 and _count(make) == 0


@pytest.mark.parametrize("key", ["", "   ", "x" * 256])
def test_bad_idempotency_key_is_400(client, make, key):
    cid, rid = make.customer_with_recipient()
    r = client.post(
        "/transfers",
        json={"customerId": cid, "recipientId": rid, "amount": 50},
        headers={"Idempotency-Key": key},
    )
    assert r.status_code == 400 and r.json()["error"] == "invalid_request"


def test_simultaneous_requests_with_one_key_create_one_transfer(client, make):
    cid, rid = make.customer_with_recipient()
    body = {"customerId": cid, "recipientId": rid, "amount": 100}

    def send(_):
        return client.post("/transfers", json=body, headers={"Idempotency-Key": "race"}).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(send, range(8)))
    assert codes.count(201) == 1 and codes.count(200) == 7
    assert _count(make) == 1
