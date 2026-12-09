"""Wiremit transfers API."""

from __future__ import annotations

import logging
import pathlib
from contextlib import asynccontextmanager

import psycopg
from fastapi import Depends, FastAPI, Header, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import ConnectionPool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import db
from app.config import build_conninfo
from app.fees import quote
from app.schemas import (
    MAX_ID,
    CustomerCreate,
    CustomerOut,
    RecipientCreate,
    RecipientOut,
    StatusUpdate,
    TransferCreate,
    TransferOut,
)

log = logging.getLogger("wiremit")

STATIC_DIR = pathlib.Path(__file__).resolve().parent / "static"

TransferId = Path(gt=0, le=MAX_ID, description="Transfer id")
CustomerId = Path(gt=0, le=MAX_ID, description="Customer id")


class ApiError(Exception):
    """An error with a deliberate HTTP status and a client-safe message."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def error_response(status_code: int, code: str, message: str, **extra) -> JSONResponse:
    return JSONResponse(
        status_code=status_code, content={"error": code, "message": message, **extra}
    )


def _describe(error: dict) -> str:
    """Turn one pydantic/FastAPI validation error into a plain-English sentence."""
    loc = [str(part) for part in error["loc"] if part not in ("body", "query", "path")]
    field = ".".join(loc) or "request body"
    kind = error["type"]
    if kind == "missing":
        return f"{field} is required"
    if kind == "value_error":  # raised by our own validators; message is already clear
        return str(error["msg"]).removeprefix("Value error, ")
    if kind in ("int_type", "int_parsing", "int_from_float", "int_parsing_size"):
        return f"{field} must be a whole number"
    if error["loc"][:1] == ("query",) and kind in ("greater_than_equal", "less_than_equal"):
        return f"{field}: {error['msg'].lower()}"
    if kind in ("greater_than", "less_than_equal"):
        return f"{field} must be a whole number between 1 and {MAX_ID}"
    if kind == "literal_error":
        return f"{field} must be one of {error['ctx']['expected']}"
    if kind == "json_invalid":
        return "request body is not valid JSON"
    if kind == "model_attributes_type":
        return "request body must be a JSON object"
    return f"{field}: {error['msg']}"


def get_pool(request: Request) -> ConnectionPool:
    return request.app.state.pool


def create_app(conninfo: str | None = None) -> FastAPI:
    """Application factory. ``conninfo`` is optional; default is the POSTGRES_* env vars."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = db.create_pool(conninfo or build_conninfo())
        pool.open(wait=False)  # start even if the DB is not up yet; /health will say so
        app.state.pool = pool
        try:
            yield
        finally:
            pool.close()

    app = FastAPI(title="Wiremit Transfers", version="1.0.0", lifespan=lifespan)

    # ---- error handling: one consistent JSON shape for every error --------------

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return error_response(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        problems = [_describe(e) for e in exc.errors()]
        return error_response(
            400, "invalid_request", "; ".join(problems), details=problems
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        return error_response(exc.status_code, "http_error", str(exc.detail))

    @app.exception_handler(psycopg.OperationalError)  # includes pool timeouts
    async def _db_down(_: Request, exc: psycopg.OperationalError):
        log.error("database unavailable: %s", exc)
        return error_response(503, "database_unavailable", "The database is unavailable")

    # ---- endpoints ---------------------------------------------------------------

    @app.get("/health")
    def health(pool: ConnectionPool = Depends(get_pool)):
        try:
            with pool.connection(timeout=2) as conn:
                db.check_connection(conn)
        except Exception as exc:  # any failure to reach the DB means "not healthy"
            log.error("health check failed: %s", exc)
            return error_response(503, "database_unavailable", "Cannot reach the database")
        return {"status": "ok"}

    @app.post("/transfers", response_model=TransferOut, status_code=201)
    def create_transfer(
        body: TransferCreate,
        response: Response,
        idempotency_key: str | None = Header(
            None,
            description="Optional. Repeat a request with the same key and you get the "
            "original transfer back (200) instead of a second one.",
        ),
        pool: ConnectionPool = Depends(get_pool),
    ):
        key = None
        if idempotency_key is not None:
            key = idempotency_key.strip()
            if not 1 <= len(key) <= 255 or not key.isprintable():
                raise ApiError(
                    400,
                    "invalid_request",
                    "Idempotency-Key must be 1-255 printable characters",
                )
        q = quote(body.amount)  # amount already validated; this adds fee and total
        with pool.connection() as conn:
            row = db.insert_transfer(
                conn, body.customerId, body.recipientId, q.amount, q.fee, q.total, key
            )
            if row is None and key is not None:
                earlier = db.get_transfer_by_key(conn, body.customerId, key)
                if earlier is not None:
                    if (
                        earlier["recipient_id"] != body.recipientId
                        or earlier["amount"] != q.amount
                    ):
                        raise ApiError(
                            409,
                            "idempotency_conflict",
                            "this Idempotency-Key was already used for a different request",
                        )
                    response.status_code = 200  # a replay: nothing new was created
                    response.headers["Location"] = f"/transfers/{earlier['id']}"
                    return TransferOut.from_row(earlier)
            if row is None:
                if not db.customer_exists(conn, body.customerId):
                    raise ApiError(400, "invalid_request", f"customerId {body.customerId} does not exist")
                # Same message whether the recipient is missing or owned by someone
                # else, so one customer cannot probe for another's recipient ids.
                raise ApiError(
                    400,
                    "invalid_request",
                    f"recipientId {body.recipientId} is not a saved recipient "
                    f"of customer {body.customerId}",
                )
        response.headers["Location"] = f"/transfers/{row['id']}"
        return TransferOut.from_row(row)

    @app.get("/transfers/{transfer_id}", response_model=TransferOut)
    def get_transfer(transfer_id: int = TransferId, pool: ConnectionPool = Depends(get_pool)):
        with pool.connection() as conn:
            row = db.get_transfer(conn, transfer_id)
        if row is None:
            raise ApiError(404, "not_found", f"transfer {transfer_id} not found")
        return TransferOut.from_row(row)

    @app.patch("/transfers/{transfer_id}/cancel", response_model=TransferOut)
    def cancel_transfer(transfer_id: int = TransferId, pool: ConnectionPool = Depends(get_pool)):
        with pool.connection() as conn:
            row = db.cancel_pending_transfer(conn, transfer_id)
            if row is None:
                current = db.get_transfer(conn, transfer_id)
                if current is None:
                    raise ApiError(404, "not_found", f"transfer {transfer_id} not found")
                raise ApiError(
                    409,
                    "conflict",
                    f"transfer {transfer_id} is {current['status']}; "
                    "only PENDING transfers can be cancelled",
                )
        return TransferOut.from_row(row)

    @app.patch("/transfers/{transfer_id}/status", response_model=TransferOut)
    def set_transfer_status(
        body: StatusUpdate,
        transfer_id: int = TransferId,
        pool: ConnectionPool = Depends(get_pool),
    ):
        """Settle a PENDING transfer as PAID or FAILED (e.g. from a payment provider)."""
        with pool.connection() as conn:
            row = db.settle_pending_transfer(conn, transfer_id, body.status)
            if row is None:
                current = db.get_transfer(conn, transfer_id)
                if current is None:
                    raise ApiError(404, "not_found", f"transfer {transfer_id} not found")
                raise ApiError(
                    409,
                    "conflict",
                    f"transfer {transfer_id} is {current['status']}; "
                    "only PENDING transfers can change status",
                )
        return TransferOut.from_row(row)

    @app.get("/customers/{customer_id}/transfers", response_model=list[TransferOut])
    def list_customer_transfers(
        response: Response,
        customer_id: int = CustomerId,
        status: str | None = Query(None, description="PENDING, PAID, FAILED or CANCELLED"),
        limit: int = Query(50, ge=1, le=200, description="Page size (1-200)"),
        offset: int = Query(0, ge=0, description="How many transfers to skip"),
        pool: ConnectionPool = Depends(get_pool),
    ):
        wanted = None
        if status is not None:
            wanted = status.strip().upper()
            if wanted not in db.STATUSES:
                raise ApiError(
                    400,
                    "invalid_request",
                    f"status must be one of {', '.join(db.STATUSES)}",
                )
        with pool.connection() as conn:
            if not db.customer_exists(conn, customer_id):
                raise ApiError(404, "not_found", f"customer {customer_id} not found")
            rows = db.list_customer_transfers(conn, customer_id, wanted, limit, offset)
            response.headers["X-Total-Count"] = str(
                db.count_customer_transfers(conn, customer_id, wanted)
            )
        return [TransferOut.from_row(r) for r in rows]

    # ---- read-only lookups used by the demo page (no authentication yet) -----------

    @app.get("/customers", response_model=list[CustomerOut])
    def list_customers(pool: ConnectionPool = Depends(get_pool)):
        with pool.connection() as conn:
            return [CustomerOut.from_row(r) for r in db.list_customers(conn)]

    @app.post("/customers", response_model=CustomerOut, status_code=201)
    def create_customer(
        body: CustomerCreate, response: Response, pool: ConnectionPool = Depends(get_pool)
    ):
        with pool.connection() as conn:
            row = db.insert_customer(conn, body.fullName, body.email)
        if row is None:
            raise ApiError(409, "conflict", f"a customer with email {body.email} already exists")
        response.headers["Location"] = f"/customers/{row['id']}"
        return CustomerOut.from_row(row)

    @app.post(
        "/customers/{customer_id}/recipients", response_model=RecipientOut, status_code=201
    )
    def create_recipient(
        body: RecipientCreate,
        response: Response,
        customer_id: int = CustomerId,
        pool: ConnectionPool = Depends(get_pool),
    ):
        with pool.connection() as conn:
            row = db.insert_recipient(
                conn, customer_id, body.fullName, body.phone, body.countryCode
            )
        if row is None:
            raise ApiError(404, "not_found", f"customer {customer_id} not found")
        return RecipientOut.from_row(row)

    @app.get("/customers/{customer_id}/recipients", response_model=list[RecipientOut])
    def list_customer_recipients(
        customer_id: int = CustomerId, pool: ConnectionPool = Depends(get_pool)
    ):
        with pool.connection() as conn:
            if not db.customer_exists(conn, customer_id):
                raise ApiError(404, "not_found", f"customer {customer_id} not found")
            return [RecipientOut.from_row(r) for r in db.list_recipients(conn, customer_id)]

    # ---- the demo web page -----------------------------------------------------------

    @app.get("/", include_in_schema=False)
    def index():
        # no-cache so edits to the page show up on a normal refresh
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    return app


app = create_app()
