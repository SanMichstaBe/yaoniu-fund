"""
Pre-action portfolio impact simulator.

This is a static preview for local decision support. It does not place orders,
persist data, or override the remote AI decision.
"""

from yaoniu_fund.domain.portfolio_rebalancer import classify_fund
from yaoniu_fund.domain.portfolio_risk_manager import PortfolioRiskManager
from yaoniu_fund.domain.risk_budget import RiskBudgetManager

REDUCTION_ACTIONS = {"sell", "reduce", "stop_loss", "take_profit", "drawdown"}


def simulate_action(holdings, total_value, action_kind, fund_code="", fund_name="", amount=0, manager=None):
    holdings = list(holdings or [])
    manager = manager or RiskBudgetManager()
    total_value = max(_to_float(total_value), 0.0)
    amount = max(_to_float(amount), 0.0)
    fund_code = str(fund_code or "").strip()
    fund_name = str(fund_name or "").strip()
    action_kind = str(action_kind or "buy").strip()

    target = _find_holding(holdings, fund_code)
    if target and not fund_name:
        fund_name = str(target.get("name", "") or fund_code)
    current_value = _to_float(target.get("amount")) if target else 0.0
    before_total = total_value

    if action_kind in REDUCTION_ACTIONS:
        actual_delta = -min(amount, current_value)
        after_fund_value = max(current_value + actual_delta, 0.0)
        after_total = max(before_total + actual_delta, 0.0)
        action_label = "卖出/减仓"
    else:
        actual_delta = amount
        after_fund_value = current_value + amount
        after_total = before_total + amount
        action_label = "买入/加仓"

    before_weight = _pct(current_value, before_total)
    after_weight = _pct(after_fund_value, after_total)
    category = classify_fund(fund_name or fund_code)
    theme = PortfolioRiskManager._classify(fund_name or fund_code)
    before_category_value = _group_value(holdings, classify_fund, category)
    before_theme_value = _group_value(holdings, PortfolioRiskManager._classify, theme)
    after_category_value = max(before_category_value + actual_delta, 0.0)
    after_theme_value = max(before_theme_value + actual_delta, 0.0)

    checks = _budget_checks(
        code=fund_code,
        category=category,
        theme=theme,
        after_weight=after_weight,
        after_category_weight=_pct(after_category_value, after_total),
        after_theme_weight=_pct(after_theme_value, after_total),
        manager=manager,
    )
    notes = _notes(action_label, amount, actual_delta, before_total, after_total, checks)
    return {
        "action_label": action_label,
        "fund_code": fund_code,
        "fund_name": fund_name or fund_code,
        "category": category,
        "theme": theme,
        "amount": round(amount, 2),
        "current_value": round(current_value, 2),
        "after_fund_value": round(after_fund_value, 2),
        "before_total": round(before_total, 2),
        "after_total": round(after_total, 2),
        "before_weight": round(before_weight, 2),
        "after_weight": round(after_weight, 2),
        "category_before_weight": round(_pct(before_category_value, before_total), 2),
        "category_after_weight": round(_pct(after_category_value, after_total), 2),
        "theme_before_weight": round(_pct(before_theme_value, before_total), 2),
        "theme_after_weight": round(_pct(after_theme_value, after_total), 2),
        "checks": checks,
        "notes": notes,
        "headline": _headline(action_label, fund_name or fund_code, amount, before_weight, after_weight, checks),
    }


def _budget_checks(code, category, theme, after_weight, after_category_weight, after_theme_weight, manager):
    checks = []
    single_cap = manager.fund_caps().get(code) if code else None
    if not single_cap:
        single_cap = manager.single_fund_cap()
    checks.append(_check("单只基金", code or "目标基金", after_weight, _to_float(single_cap)))
    category_cap = manager.category_caps().get(category)
    if category_cap:
        checks.append(_check("资产大类", category, after_category_weight, _to_float(category_cap)))
    theme_cap = manager.theme_caps().get(theme)
    if theme_cap:
        checks.append(_check("行业主题", theme, after_theme_weight, _to_float(theme_cap)))
    return checks


def _check(scope, name, value, cap):
    return {
        "范围": scope,
        "对象": name,
        "执行后占比": round(value, 2),
        "上限": round(cap, 2),
        "状态": "超限" if cap > 0 and value > cap else "可执行",
        "超出": round(max(value - cap, 0.0), 2) if cap > 0 else 0.0,
    }


def _notes(action_label, amount, actual_delta, before_total, after_total, checks):
    notes = []
    if amount <= 0:
        notes.append("请先输入本次计划金额，系统才会估算占比变化。")
    if action_label == "卖出/减仓" and abs(actual_delta) < amount:
        notes.append("计划卖出金额超过当前基金市值，已按当前市值裁剪。")
    if before_total <= 0 and after_total > 0:
        notes.append("当前组合市值为 0，本次模拟按新增资金建仓口径估算。")
    if any(item["状态"] == "超限" for item in checks):
        notes.append("执行后会触及风险预算，请先降低金额、分批或调整目标。")
    if not notes:
        notes.append("本次模拟未触及已配置风险预算；仍需自行核对交易确认时间和净值波动。")
    return notes


def _headline(action_label, fund_name, amount, before_weight, after_weight, checks):
    if amount <= 0:
        return "输入金额后可预览执行影响。"
    state = "，触及风险预算" if any(item["状态"] == "超限" for item in checks) else "，未触及已配置预算"
    return (
        action_label
        + " "
        + fund_name
        + " 约 "
        + f"{amount:,.0f}"
        + " 元后，单只占比 "
        + f"{before_weight:.1f}% → {after_weight:.1f}%"
        + state
        + "。"
    )


def _find_holding(holdings, code):
    code = str(code or "").strip()
    for holding in holdings:
        holding = _as_dict(holding)
        if str(holding.get("code", "")).strip() == code:
            return holding
    return None


def _group_value(holdings, classifier, target):
    total = 0.0
    for holding in holdings or []:
        holding = _as_dict(holding)
        if classifier(holding.get("name", "")) == target:
            total += _to_float(holding.get("amount"))
    return total


def _pct(value, total):
    return float(value) / float(total) * 100 if total else 0.0


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _as_dict(value):
    return value if isinstance(value, dict) else {}
