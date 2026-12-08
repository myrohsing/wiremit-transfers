"""Fee and amount rules for Wiremit transfers.

Business rules
    * Fee = 3% of the amount, rounded half-up to the cent, with a minimum of USD 2.00.
    * The customer pays amount + fee.
    * Amounts must be between USD 10.00 and USD 1,000.00 (inclusive).

What was wrong with the original function
    1. ``amount * 0.3``      -> 30% instead of 3%.
    2. ``fee == 2``          -> a comparison, not an assignment, so the minimum fee
                                was never applied.
    3. ``round(fee)``        -> rounded to whole dollars (fees are in cents) and
                                Python's round() is banker's rounding (2.5 -> 2).
    4. float arithmetic      -> binary floats cannot represent most decimal amounts
                                exactly; money must use Decimal.
    5. no input validation   -> negative, zero, NaN, None and bool were accepted.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import NamedTuple

FEE_RATE = Decimal("0.03")
MIN_FEE = Decimal("2.00")
MIN_AMOUNT = Decimal("10.00")
MAX_AMOUNT = Decimal("1000.00")
CENT = Decimal("0.01")


class Quote(NamedTuple):
    amount: Decimal
    fee: Decimal
    total: Decimal


def to_money(value: object) -> Decimal:
    """Convert ``value`` to a Decimal with exactly two decimal places.

    Accepts int, float, str and Decimal. Raises ValueError (never anything else)
    for bool, None, non-numeric text, NaN/Infinity, absurdly large numbers, and
    values with more than two decimal places (we never silently round the amount
    a customer asked to send).
    """
    if value is None or isinstance(value, bool):
        raise ValueError("amount must be a number")

    if isinstance(value, float):
        # repr() is the shortest string that round-trips, so 66.67 becomes
        # Decimal('66.67') rather than 66.670000000000007105...
        value = repr(value)

    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("amount must be a number") from None

    if not number.is_finite():
        raise ValueError("amount must be a finite number")
    if number.adjusted() >= 12:
        raise ValueError("amount is too large")

    try:
        cents = number.quantize(CENT)
    except InvalidOperation:
        raise ValueError("amount must have at most 2 decimal places") from None
    if cents != number:
        raise ValueError("amount must have at most 2 decimal places")
    return cents


def calculate_fee(amount: object) -> Decimal:
    """Return the Wiremit fee for ``amount`` as a Decimal rounded to cents."""
    value = to_money(amount)
    if value <= 0:
        raise ValueError("amount must be greater than zero")
    fee = (value * FEE_RATE).quantize(CENT, rounding=ROUND_HALF_UP)
    return max(fee, MIN_FEE)


def validate_amount(amount: object) -> Decimal:
    """Check ``amount`` is a valid transfer amount (10.00-1000.00) and return it."""
    value = to_money(amount)
    if not (MIN_AMOUNT <= value <= MAX_AMOUNT):
        raise ValueError(f"amount must be between {MIN_AMOUNT} and {MAX_AMOUNT}")
    return value


def quote(amount: object) -> Quote:
    """Validate ``amount`` and return the amount, fee and total the customer pays."""
    value = validate_amount(amount)
    fee = calculate_fee(value)
    return Quote(amount=value, fee=fee, total=value + fee)
