"""Shared Decimal money/share arithmetic for local ledger write paths.

Mirrors the precision contract used by the DCA confirmation center so buy/sell,
pending-order confirmation, and imports do not drift on float rounding.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal, DecimalException, InvalidOperation, localcontext

MONEY_QUANTUM = Decimal("0.01")
UNIT_QUANTUM = Decimal("0.0001")


class LedgerMathError(ValueError):
    def __init__(self, error_code, message):
        super().__init__(message)
        self.error_code = str(error_code)
        self.message = str(message)


def money(value, *, error_code="invalid_amount", message="金额无效"):
    return _positive_quantized(value, MONEY_QUANTUM, error_code, message)


def non_negative_money(value, *, error_code="invalid_amount", message="金额无效"):
    return _non_negative_quantized(value, MONEY_QUANTUM, error_code, message)


def signed_money(value, *, error_code="invalid_amount", message="金额无效"):
    number = _finite_decimal(value, error_code, message)
    return _quantize(number, MONEY_QUANTUM, error_code, message)


def unit(value, *, error_code="invalid_unit", message="净值或份额无效"):
    return _positive_quantized(value, UNIT_QUANTUM, error_code, message)


def non_negative_unit(value, *, error_code="invalid_unit", message="净值或份额无效"):
    return _non_negative_quantized(value, UNIT_QUANTUM, error_code, message)


def to_float(number, *, error_code="invalid_number", message="数值无效"):
    try:
        result = float(number)
    except (OverflowError, TypeError, ValueError) as exc:
        raise LedgerMathError(error_code, message) from exc
    if not math.isfinite(result):
        raise LedgerMathError(error_code, message)
    return result


def resolve_amount_nav_shares(
    amount=None,
    actual_nav=None,
    actual_shares=None,
    *,
    require_amount=True,
):
    """Resolve trade facts without reading market data.

    Rules (same spirit as DCA confirmation):
    - amount is the money authority when provided
    - at least one of actual_nav / actual_shares is required
    - the missing of nav/shares is computed exactly
    - if both nav and shares are provided they must match amount
    """
    nav_provided = not _is_blank(actual_nav)
    shares_provided = not _is_blank(actual_shares)
    amount_provided = not _is_blank(amount)

    if require_amount and not amount_provided:
        raise LedgerMathError("invalid_amount", "金额必须大于 0")
    if not nav_provided and not shares_provided:
        raise LedgerMathError(
            "nav_or_shares_required",
            "请填写真实成交净值或确认份额，禁止用最新净值冒充成交",
        )

    amount_dec = None
    if amount_provided:
        amount_dec = money(amount, error_code="invalid_amount", message="金额必须大于 0")

    if nav_provided and shares_provided:
        nav_dec = unit(actual_nav, error_code="invalid_nav", message="成交净值必须大于 0")
        shares_dec = unit(actual_shares, error_code="invalid_shares", message="确认份额必须大于 0")
        product = _quantize(
            _multiply(nav_dec, shares_dec),
            MONEY_QUANTUM,
            "invalid_confirmation",
            "净值与份额换算金额失败",
        )
        if amount_dec is None:
            amount_dec = product
        elif product != amount_dec:
            raise LedgerMathError(
                "amount_nav_shares_mismatch",
                "金额、净值、份额三者不一致，未写入",
            )
        mode = "nav_and_shares"
    elif nav_provided:
        nav_dec = unit(actual_nav, error_code="invalid_nav", message="成交净值必须大于 0")
        if amount_dec is None:
            raise LedgerMathError("invalid_amount", "按净值确认时金额必须大于 0")
        shares_dec = _quantize(
            _divide(amount_dec, nav_dec),
            UNIT_QUANTUM,
            "invalid_confirmation",
            "按净值计算份额失败",
        )
        if shares_dec <= 0:
            raise LedgerMathError("invalid_shares", "按净值计算得到的份额无效")
        mode = "nav"
    else:
        shares_dec = unit(actual_shares, error_code="invalid_shares", message="确认份额必须大于 0")
        if amount_dec is None:
            raise LedgerMathError("invalid_amount", "按份额确认时金额必须大于 0")
        nav_dec = _quantize(
            _divide(amount_dec, shares_dec),
            UNIT_QUANTUM,
            "invalid_confirmation",
            "按份额反算净值失败",
        )
        if nav_dec <= 0:
            raise LedgerMathError("invalid_nav", "按份额反算得到的净值无效")
        mode = "shares"

    return {
        "amount": to_float(amount_dec),
        "nav": to_float(nav_dec),
        "shares": to_float(shares_dec),
        "mode": mode,
        "amount_dec": amount_dec,
        "nav_dec": nav_dec,
        "shares_dec": shares_dec,
    }


def payload_fingerprint(kind, code, amount, nav, shares, mode=""):
    return "|".join(
        [
            str(kind or "").strip(),
            str(code or "").strip(),
            f"{to_float(money(amount) if not _is_blank(amount) else Decimal('0')):.2f}",
            f"{to_float(unit(nav) if not _is_blank(nav) else Decimal('0')):.4f}",
            f"{to_float(unit(shares) if not _is_blank(shares) else Decimal('0')):.4f}",
            str(mode or "").strip(),
        ]
    )


def _is_blank(value):
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _finite_decimal(value, error_code, message):
    try:
        number = Decimal(str(value).strip())
    except (DecimalException, InvalidOperation, TypeError, ValueError, AttributeError) as exc:
        raise LedgerMathError(error_code, message) from exc
    if not number.is_finite():
        raise LedgerMathError(error_code, message)
    to_float(number, error_code=error_code, message=message)
    return number


def _positive_quantized(value, quantum, error_code, message):
    number = _finite_decimal(value, error_code, message)
    if number <= 0:
        raise LedgerMathError(error_code, message)
    rounded = _quantize(number, quantum, error_code, message)
    if rounded <= 0:
        raise LedgerMathError(error_code, message)
    return rounded


def _non_negative_quantized(value, quantum, error_code, message):
    number = _finite_decimal(value, error_code, message)
    if number < 0:
        raise LedgerMathError(error_code, message)
    return _quantize(number, quantum, error_code, message)


def _quantize(number, quantum, error_code, message):
    try:
        integer_digits = max(number.adjusted() + 1, 1) if number else 1
        decimal_places = max(-quantum.as_tuple().exponent, 0)
        precision = max(28, len(number.as_tuple().digits), integer_digits + decimal_places + 4)
        with localcontext() as context:
            context.prec = precision
            rounded = number.quantize(quantum, rounding=ROUND_HALF_UP)
    except (DecimalException, OverflowError, TypeError, ValueError) as exc:
        raise LedgerMathError(error_code, message) from exc
    if not rounded.is_finite():
        raise LedgerMathError(error_code, message)
    to_float(rounded, error_code=error_code, message=message)
    return rounded


def _multiply(left, right):
    try:
        with localcontext() as context:
            context.prec = _precision(left, right)
            return left * right
    except DecimalException as exc:
        raise LedgerMathError("invalid_confirmation", "成交数据计算失败") from exc


def _divide(left, right):
    if right == 0:
        raise LedgerMathError("invalid_confirmation", "成交数据不能除以零")
    try:
        with localcontext() as context:
            context.prec = _precision(left, right)
            return left / right
    except DecimalException as exc:
        raise LedgerMathError("invalid_confirmation", "成交数据计算失败") from exc


def _precision(*numbers):
    digit_count = sum(len(number.as_tuple().digits) for number in numbers)
    integer_digits = sum(max(number.adjusted() + 1, 1) for number in numbers if number)
    return max(50, digit_count + 16, integer_digits + 16)
