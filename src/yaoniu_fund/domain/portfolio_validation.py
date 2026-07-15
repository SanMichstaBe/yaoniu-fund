"""Pure validation and normalization rules for local portfolio ledgers."""

import copy

from .ledger_math import LedgerMathError, non_negative_money, non_negative_unit, to_float

VALID_HOLDING_STATUSES = {"open", "closed"}
VALID_PENDING_STATUSES = {"pending", "confirmed", "cancelled"}


class PortfolioValidationError(ValueError):
    """A portfolio payload violates the persisted ledger contract."""


def normalize_portfolio_data(portfolio):
    """Return a normalized deep copy of a portfolio payload."""
    if not isinstance(portfolio, list):
        raise PortfolioValidationError("持仓账本结构无效，必须是列表")

    result = copy.deepcopy(portfolio)
    seen_codes = set()
    for index, holding in enumerate(result):
        if not isinstance(holding, dict):
            raise PortfolioValidationError(f"第 {index + 1} 条持仓结构无效")

        code = str(holding.get("code") or "").strip()
        if not code:
            raise PortfolioValidationError(f"第 {index + 1} 条持仓缺少基金代码")
        if code in seen_codes:
            raise PortfolioValidationError(f"基金 {code} 存在重复持仓行")
        seen_codes.add(code)
        holding["code"] = code

        holding["cost"] = _normalized_number(
            holding.get("cost"),
            non_negative_money,
            code=code,
            field="成本",
            message="成本必须是有限且非负的金额",
        )
        if "shares" in holding:
            holding["shares"] = _normalized_number(
                holding.get("shares"),
                non_negative_unit,
                code=code,
                field="份额",
                message="份额必须是有限且非负的数值",
            )
        if "entry_nav" in holding:
            entry_nav = holding.get("entry_nav")
            holding["entry_nav"] = _normalized_number(
                0 if entry_nav in (None, "") else entry_nav,
                non_negative_unit,
                code=code,
                field="入场净值",
                message="入场净值必须是有限且非负的数值",
            )

        if "status" in holding:
            status = str(holding.get("status") or "").strip().lower()
            if status not in VALID_HOLDING_STATUSES:
                raise PortfolioValidationError(f"持仓 {code} 的持仓状态无效")
            holding["status"] = status

        _validate_record_store(holding, "execution_records", "执行流水", code)
        _validate_record_store(holding, "dca_records", "定投流水", code)
        _validate_record_store(holding, "dca_events", "定投事项", code)

        if "dca_plan" in holding and holding.get("dca_plan") is not None:
            if not isinstance(holding.get("dca_plan"), dict):
                raise PortfolioValidationError(f"持仓 {code} 的定投计划结构无效")

    return result


def normalize_pending_orders(data):
    """Return a normalized deep copy of the pending-order ledger."""
    if not isinstance(data, list):
        raise PortfolioValidationError("待确认申购账本结构无效，必须是列表")

    result = copy.deepcopy(data)
    for index, order in enumerate(result):
        if not isinstance(order, dict):
            raise PortfolioValidationError(f"第 {index + 1} 条待确认申购结构无效")

        code = str(order.get("code") or "").strip()
        if not code:
            raise PortfolioValidationError(f"第 {index + 1} 条待确认申购缺少基金代码")
        order["code"] = code
        try:
            order["amount"] = to_float(
                non_negative_money(
                    order.get("amount", 0),
                    message="申购金额必须是有限且非负的金额",
                )
            )
        except LedgerMathError as exc:
            raise PortfolioValidationError(
                f"待确认申购 {code} 的金额无效，已阻断写入"
            ) from exc

        if "status" in order:
            status = str(order.get("status") or "").strip().lower()
            if status not in VALID_PENDING_STATUSES:
                raise PortfolioValidationError(f"待确认申购 {code} 的状态无效")
            order["status"] = status

        confirmed_payload = order.get("confirmed_payload")
        if confirmed_payload is not None and not isinstance(confirmed_payload, dict):
            raise PortfolioValidationError(f"待确认申购 {code} 的确认数据结构无效")

    return result


def _normalized_number(value, validator, *, code, field, message):
    try:
        return to_float(
            validator(value, error_code="invalid_ledger_value", message=message),
            error_code="invalid_ledger_value",
            message=message,
        )
    except LedgerMathError as exc:
        raise PortfolioValidationError(
            f"持仓 {code or '未知代码'} 的{field}无效，已阻断写入（{exc.message}）"
        ) from exc


def _validate_record_store(holding, field, label, code):
    if field not in holding:
        return
    records = holding.get(field)
    if not isinstance(records, list) or not all(isinstance(record, dict) for record in records):
        raise PortfolioValidationError(f"持仓 {code} 的{label}结构无效")
