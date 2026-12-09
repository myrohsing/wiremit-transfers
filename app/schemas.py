"""Request and response models."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, PlainSerializer, field_validator

from app.fees import validate_amount

MAX_ID = 9_223_372_036_854_775_807  # largest Postgres BIGINT

# Strict: "1", 1.0 and true are rejected, only real JSON integers pass.
Id = Annotated[int, Field(strict=True, gt=0, le=MAX_ID)]

# Money is stored as NUMERIC and computed as Decimal. It is sent as a JSON number;
# values with two decimal places round-trip exactly through a double.
Money = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]


class TransferCreate(BaseModel):
    customerId: Id
    recipientId: Id
    amount: Decimal

    @field_validator("amount", mode="before")
    @classmethod
    def _check_amount(cls, value: Any) -> Decimal:
        # Raises ValueError with a clear message, reported to the client as a 400.
        return validate_amount(value)


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("fullName must not be blank")
    value = " ".join(value.split())  # trim and collapse inner whitespace
    if len(value) > 200:
        raise ValueError("fullName must be at most 200 characters")
    return value


class CustomerCreate(BaseModel):
    fullName: str
    email: str

    @field_validator("fullName", mode="before")
    @classmethod
    def _name(cls, value: Any) -> str:
        return _clean_name(value)

    @field_validator("email", mode="before")
    @classmethod
    def _email(cls, value: Any) -> str:
        if not isinstance(value, str) or not EMAIL_RE.match(value.strip()):
            raise ValueError("email must look like name@example.com")
        return value.strip()


class RecipientCreate(BaseModel):
    fullName: str
    phone: str | None = None
    countryCode: str

    @field_validator("fullName", mode="before")
    @classmethod
    def _name(cls, value: Any) -> str:
        return _clean_name(value)

    @field_validator("phone", mode="before")
    @classmethod
    def _phone(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("phone must be text")
        value = value.strip()
        if not value:
            return None
        if not re.fullmatch(r"\+?[0-9 ()-]{6,20}", value):
            raise ValueError("phone must be 6-20 digits, optionally starting with +")
        return value

    @field_validator("countryCode", mode="before")
    @classmethod
    def _country(cls, value: Any) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]{2}", value.strip()):
            raise ValueError("countryCode must be a 2-letter country code, like ZW")
        return value.strip().upper()


class StatusUpdate(BaseModel):
    """Body of PATCH /transfers/{id}/status. Only PAID and FAILED can be set."""

    status: Literal["PAID", "FAILED"]


class CustomerOut(BaseModel):
    id: int
    fullName: str
    email: str

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> CustomerOut:
        return cls(id=row["id"], fullName=row["full_name"], email=row["email"])


class RecipientOut(BaseModel):
    id: int
    customerId: int
    fullName: str
    phone: str | None
    countryCode: str

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> RecipientOut:
        return cls(
            id=row["id"],
            customerId=row["customer_id"],
            fullName=row["full_name"],
            phone=row["phone"],
            countryCode=row["country_code"],
        )


class TransferOut(BaseModel):
    id: int
    customerId: int
    recipientId: int
    amount: Money
    fee: Money
    total: Money
    status: Literal["PENDING", "PAID", "FAILED", "CANCELLED"]
    createdAt: datetime

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> TransferOut:
        return cls(
            id=row["id"],
            customerId=row["customer_id"],
            recipientId=row["recipient_id"],
            amount=row["amount"],
            fee=row["fee"],
            total=row["total"],
            status=row["status"],
            createdAt=row["created_at"],
        )
