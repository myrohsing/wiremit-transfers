"""Unit tests for the fee rules (no database needed)."""

from decimal import Decimal

import pytest

from app.fees import calculate_fee, quote, to_money, validate_amount


@pytest.mark.parametrize(
    "amount, expected",
    [
        ("10.00", "2.00"),
        ("50.00", "2.00"),
        ("66.67", "2.00"),
        ("100.00", "3.00"),
        ("1000.00", "30.00"),
    ],
)
def test_required_cases_from_the_brief(amount, expected):
    assert calculate_fee(amount) == Decimal(expected)


@pytest.mark.parametrize("amount, expected", [(10.00, 2.00), (50.00, 2.00), (66.67, 2.00), (100.00, 3.00), (1000.00, 30.00)])
def test_required_cases_as_floats(amount, expected):
    # The brief's table is written as numbers, so callers will pass floats.
    assert calculate_fee(amount) == Decimal(str(expected))


@pytest.mark.parametrize(
    "amount, expected",
    [
        ("66.66", "2.00"),    # 1.9998 -> below the minimum
        ("66.67", "2.00"),    # 2.0001 -> rounds to 2.00
        ("70.00", "2.10"),    # first amounts above the minimum
        ("83.33", "2.50"),    # 2.4999 -> 2.50
        ("75.50", "2.27"),    # 2.265 -> half-up gives 2.27 (banker's rounding would give 2.26)
        ("83.50", "2.51"),    # 2.505 -> half-up gives 2.51 (banker's rounding would give 2.50)
        ("250.50", "7.52"),   # 7.515 -> 7.52
        ("999.99", "30.00"),  # 29.9997 -> 30.00
    ],
)
def test_rounding_to_the_cent_is_half_up(amount, expected):
    assert calculate_fee(amount) == Decimal(expected)


def test_original_bug_rate_was_30_percent_not_3():
    assert calculate_fee("100.00") == Decimal("3.00")  # the old code returned 30


def test_original_bug_minimum_fee_is_enforced():
    assert calculate_fee("10.00") == Decimal("2.00")  # the old code returned 3 (no minimum)


def test_original_bug_fee_keeps_cents():
    assert calculate_fee("150.00") == Decimal("4.50")  # the old code rounded to a whole number


@pytest.mark.parametrize("value", [100, 100.0, "100", "100.00", " 100.00 ", Decimal("100"), Decimal("100.00")])
def test_all_numeric_input_types_give_the_same_answer(value):
    assert calculate_fee(value) == Decimal("3.00")


def test_result_is_a_decimal_with_exactly_two_places():
    fee = calculate_fee("100")
    assert isinstance(fee, Decimal)
    assert fee.as_tuple().exponent == -2


@pytest.mark.parametrize(
    "bad",
    [0, "0", -1, -50.5, None, True, False, "", "abc", "1,000", "NaN", "Infinity", "-Infinity",
     10.001, "66.675", "1e100", 10**15, [], {}],
)
def test_invalid_input_raises_value_error(bad):
    with pytest.raises(ValueError):
        calculate_fee(bad)


def test_to_money_accepts_trailing_zeros_but_not_extra_precision():
    assert to_money("12.500") == Decimal("12.50")
    with pytest.raises(ValueError, match="2 decimal places"):
        to_money("12.501")


@pytest.mark.parametrize("amount", ["10", "10.00", "1000", "1000.00", "500.55"])
def test_validate_amount_accepts_the_inclusive_range(amount):
    assert validate_amount(amount) == Decimal(amount)


@pytest.mark.parametrize("amount", ["9.99", "0.01", "1000.01", "5000", 9.99])
def test_validate_amount_rejects_out_of_range(amount):
    with pytest.raises(ValueError, match=r"between 10\.00 and 1000\.00"):
        validate_amount(amount)


@pytest.mark.parametrize(
    "amount, fee, total",
    [("10", "2.00", "12.00"), ("100", "3.00", "103.00"), ("66.67", "2.00", "68.67"), ("1000", "30.00", "1030.00")],
)
def test_quote_total_is_amount_plus_fee(amount, fee, total):
    q = quote(amount)
    assert (q.amount, q.fee, q.total) == (Decimal(amount), Decimal(fee), Decimal(total))
    assert q.total == q.amount + q.fee


def test_quote_rejects_out_of_range_amounts():
    with pytest.raises(ValueError):
        quote("9.99")
