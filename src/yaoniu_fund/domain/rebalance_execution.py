"""
Fund-level rebalance execution and portfolio risk budget.

Turns the category-level rebalance plan into concrete per-fund buy/sell
suggestions with optional staged (batched) execution, and shows how much of
each category / single-fund risk budget the current portfolio consumes.
Pure calculation; it never trades.
"""

from yaoniu_fund.domain.portfolio_rebalancer import TARGET_PROFILES, classify_fund

SINGLE_FUND_CAP = 25.0  # single-fund weight ceiling (%)
CATEGORY_BAND = 2.0  # within +/- this of target counts as on-budget (%)

BUDGET_STATUS_LABELS = {
    "over": "超配",
    "ok": "达标",
    "under": "欠配",
}


def build_risk_budget(holdings, total_value, profile="平衡"):
    total_value = float(total_value or 0)
    target = TARGET_PROFILES.get(profile, TARGET_PROFILES["平衡"])

    by_category = {}
    for holding in holdings or []:
        category = classify_fund(holding.get("name", ""))
        by_category[category] = by_category.get(category, 0.0) + _amount(holding)

    categories = []
    for category, target_pct in target.items():
        current_pct = by_category.get(category, 0.0) / total_value * 100 if total_value > 0 else 0
        diff = current_pct - target_pct
        if diff > CATEGORY_BAND:
            status = "over"
        elif diff < -CATEGORY_BAND:
            status = "under"
        else:
            status = "ok"
        categories.append(
            {
                "category": category,
                "current_pct": round(current_pct, 1),
                "target_pct": round(target_pct, 1),
                "diff": round(diff, 1),
                "status": status,
                "status_label": BUDGET_STATUS_LABELS[status],
                "usage_pct": round(current_pct / target_pct * 100) if target_pct > 0 else 0,
            }
        )

    over_funds = []
    for holding in holdings or []:
        weight = _amount(holding) / total_value * 100 if total_value > 0 else 0
        if weight > SINGLE_FUND_CAP:
            over_funds.append(
                {
                    "code": holding.get("code", ""),
                    "name": holding.get("name", ""),
                    "weight": round(weight, 1),
                }
            )
    over_funds.sort(key=lambda item: item["weight"], reverse=True)

    return {
        "single_fund_cap": SINGLE_FUND_CAP,
        "categories": categories,
        "over_funds": over_funds,
        "headline": _budget_headline(categories, over_funds),
    }


def build_execution_checklist(rebalance_plan, holdings, total_value=None, batches=3):
    batches = max(1, min(4, int(batches or 1)))
    rebalance_plan = rebalance_plan or {}
    rows = rebalance_plan.get("rows", []) or []
    if total_value is None:
        total_value = rebalance_plan.get("total_value", 0)
    total_value = float(total_value or 0)

    funds_by_category = {}
    for holding in holdings or []:
        category = classify_fund(holding.get("name", ""))
        funds_by_category.setdefault(category, []).append(holding)

    items = []
    notes = []
    for row in rows:
        category = row.get("资产类别")
        amount = float(row.get("建议金额", 0) or 0)  # + buy / - sell
        if amount == 0:
            continue
        funds = funds_by_category.get(category, [])
        if amount > 0 and not funds:
            notes.append(category + " 需要补足约 " + _money(amount) + "，但当前没有该类基金，需先选择标的。")
            continue
        if amount > 0:
            allocations = _allocate_buy(funds, amount)
        else:
            allocations = _allocate_sell(funds, abs(amount))
        direction = "买入" if amount > 0 else "卖出"
        for fund, fund_amount in allocations:
            if fund_amount <= 0:
                continue
            signed = fund_amount if amount > 0 else -fund_amount
            items.append(
                {
                    "category": category,
                    "fund_code": fund.get("code", ""),
                    "fund_name": fund.get("name", "") or fund.get("code", ""),
                    "direction": direction,
                    "amount": round(fund_amount),
                    "batches": batches,
                    "per_batch": round(fund_amount / batches),
                    "current_weight": round(_amount(fund) / total_value * 100, 1) if total_value > 0 else 0,
                    "projected_weight": _projected_weight(fund, signed, total_value),
                }
            )

    return {
        "batches": batches,
        "items": items,
        "notes": notes,
        "summary": _exec_summary(items, notes, batches),
    }


def _allocate_sell(funds, amount):
    """Trim from the largest-weight fund first, capped at each fund's holdings."""
    ranked = sorted(funds, key=_amount, reverse=True)
    allocations = []
    remaining = amount
    for fund in ranked:
        if remaining <= 0:
            break
        take = min(_amount(fund), remaining)
        if take > 0:
            allocations.append((fund, take))
            remaining -= take
    return allocations


def _allocate_buy(funds, amount):
    """Distribute the top-up across funds proportionally to current weight."""
    total = sum(_amount(fund) for fund in funds)
    if total <= 0:
        share = amount / len(funds)
        return [(fund, share) for fund in funds]
    return [(fund, amount * _amount(fund) / total) for fund in funds]


def _projected_weight(fund, signed_delta, total_value):
    # Rebalancing rotates money between funds, so the portfolio total stays put.
    new_held = max(0.0, _amount(fund) + signed_delta)
    return round(new_held / total_value * 100, 1) if total_value > 0 else 0


def _budget_headline(categories, over_funds):
    over = [c for c in categories if c["status"] == "over"]
    under = [c for c in categories if c["status"] == "under"]
    parts = []
    if over:
        parts.append("超配 " + "、".join(c["category"] for c in over))
    if under:
        parts.append("欠配 " + "、".join(c["category"] for c in under))
    if over_funds:
        parts.append(str(len(over_funds)) + " 只基金超过 " + str(int(SINGLE_FUND_CAP)) + "% 单只上限")
    if not parts:
        return "组合配置在风险预算内，无明显超配或单只超限。"
    return "需要留意：" + "；".join(parts) + "。"


def _exec_summary(items, notes, batches):
    if not items and not notes:
        return "当前配置接近目标，无需基金级调整。"
    buy = sum(item["amount"] for item in items if item["direction"] == "买入")
    sell = sum(item["amount"] for item in items if item["direction"] == "卖出")
    bits = []
    if sell:
        bits.append("卖出约 " + _money(sell))
    if buy:
        bits.append("买入约 " + _money(buy))
    text = "、".join(bits) if bits else "无金额变动"
    text = "算术测算 " + text + "，可分 " + str(batches) + " 批模拟。"
    if notes:
        text += "另有 " + str(len(notes)) + " 类需先选择标的。"
    text += " 是否真正调仓由远程 AI 判断。"
    return text


def _amount(holding):
    return float((holding or {}).get("amount", 0) or 0)


def _money(value):
    return f"{float(value or 0):,.0f} 元"
