"""
Capital allocation arithmetic domain helper.

Turns a user-entered amount into a staged *arithmetic* split using target
category weights, single-fund caps and opportunity-radar facts.

This is NOT an investment decision brain: it does not decide buy/sell.
Whether to execute any row is owned by remote AI + the user. No trading.
"""

from yaoniu_fund.domain.opportunity_radar import build_opportunity_radar
from yaoniu_fund.domain.portfolio_rebalancer import TARGET_PROFILES, classify_fund
from yaoniu_fund.domain.risk_budget import RiskBudgetManager

CAPITAL_MODE_TARGET_TOTAL = "target_total"
CAPITAL_MODE_NEW_MONEY = "new_money"

MODE_LABELS = {
    CAPITAL_MODE_TARGET_TOTAL: "最终总资产，包括当前持仓",
    CAPITAL_MODE_NEW_MONEY: "新增可投资资金，不包括当前持仓",
}

STYLE_TO_PROFILE = {
    "保守": "稳健",
    "平衡": "平衡",
    "激进": "进取",
}

STYLE_SETTINGS = {
    "保守": {"reserve_pct": 20, "first_pct": 25, "months": 6, "new_fund_cap_pct": 5},
    "平衡": {"reserve_pct": 10, "first_pct": 35, "months": 4, "new_fund_cap_pct": 8},
    "激进": {"reserve_pct": 5, "first_pct": 50, "months": 3, "new_fund_cap_pct": 10},
}


def build_capital_allocation_plan(
    holdings,
    current_total,
    input_amount,
    capital_mode=CAPITAL_MODE_NEW_MONEY,
    advice_style="平衡",
    snapshots=None,
    watch_candidates=None,
    risk_manager=None,
    min_item_amount=1000,
):
    """Build a staged allocation plan for fresh capital.

    capital_mode:
    - target_total: input_amount is the desired final fund account size.
    - new_money: input_amount is extra investable cash on top of holdings.
    """
    holdings = holdings or []
    current_total = _money_value(current_total)
    input_amount = _money_value(input_amount)
    capital_mode = capital_mode if capital_mode in MODE_LABELS else CAPITAL_MODE_NEW_MONEY
    advice_style = _normalize_style(advice_style)
    settings = STYLE_SETTINGS[advice_style]
    risk_manager = risk_manager or RiskBudgetManager()

    if capital_mode == CAPITAL_MODE_TARGET_TOTAL:
        target_total = max(input_amount, current_total)
        deployable = max(0.0, input_amount - current_total)
    else:
        deployable = max(0.0, input_amount)
        target_total = current_total + deployable

    profile = STYLE_TO_PROFILE[advice_style]
    target = TARGET_PROFILES[profile]
    current_by_category = _current_by_category(holdings)
    reserve_amount = _round_money(deployable * settings["reserve_pct"] / 100)
    allocatable = max(0.0, deployable - reserve_amount)

    category_rows = _category_rows(target, current_by_category, target_total)
    plan_rows, unassigned = _allocate_to_categories(
        holdings=holdings,
        category_rows=category_rows,
        allocatable=allocatable,
        target_total=target_total,
        advice_style=advice_style,
        snapshots=snapshots,
        watch_candidates=watch_candidates,
        risk_manager=risk_manager,
        min_item_amount=min_item_amount,
    )

    reserve_reasons = []
    if reserve_amount > 0:
        reserve_reasons.append(_style_reserve_reason(advice_style))
    if unassigned > 0:
        reserve_amount += unassigned
        reserve_reasons.append("有些目标类别暂无合适标的，先留作待选标的资金。")

    if reserve_amount > 0:
        plan_rows.append({
            "type": "保留现金",
            "category": "现金/等待",
            "code": "",
            "name": "暂留现金或等待回撤",
            "amount": _round_money(reserve_amount),
            "first_amount": 0,
            "schedule": "暂不买入",
            "reason": "；".join(reserve_reasons) if reserve_reasons else "保留机动资金。",
            "risk_note": "现金不是收益承诺，只是为了避免一次性打满和留出后续回撤空间。",
        })

    planned_amount = sum(row["amount"] for row in plan_rows if row["type"] != "保留现金")
    first_amount = sum(row["first_amount"] for row in plan_rows)
    return {
        "capital_mode": capital_mode,
        "capital_mode_label": MODE_LABELS[capital_mode],
        "advice_style": advice_style,
        "target_profile": profile,
        "input_amount": _round_money(input_amount),
        "current_total": _round_money(current_total),
        "deployable_amount": _round_money(deployable),
        "target_total": _round_money(target_total),
        "reserve_amount": _round_money(reserve_amount),
        "planned_amount": _round_money(planned_amount),
        "first_amount": _round_money(first_amount),
        "category_rows": category_rows,
        "rows": plan_rows,
        "summary": _summary(deployable, planned_amount, reserve_amount, advice_style, capital_mode),
        "data_scope": (
            "资金配置基于当前本地持仓、目标资产比例、风险预算和回调机会雷达；"
            "不自动交易，不保证收益，未接入真实账户现金和盘中行情。"
        ),
    }


def _allocate_to_categories(
    holdings,
    category_rows,
    allocatable,
    target_total,
    advice_style,
    snapshots,
    watch_candidates,
    risk_manager,
    min_item_amount,
):
    if allocatable <= 0:
        return [], 0.0

    positive = [row for row in category_rows if row["deficit_amount"] > 0]
    total_deficit = sum(row["deficit_amount"] for row in positive)
    if total_deficit <= 0:
        positive = category_rows
        total_deficit = sum(row["target_amount"] for row in positive)
    if total_deficit <= 0:
        return [], allocatable

    opportunity = {
        item["code"]: item
        for item in build_opportunity_radar(
            holdings, snapshots=snapshots, total_value=max(target_total, 1)
        )
    }
    watch_by_category = _watch_by_category(watch_candidates)

    rows = []
    unassigned = 0.0
    remaining = allocatable
    for index, category in enumerate(positive):
        if remaining <= 0:
            break
        raw_amount = allocatable * category["deficit_amount"] / total_deficit
        if index == len(positive) - 1:
            raw_amount = remaining
        category_amount = min(remaining, raw_amount)
        remaining -= category_amount
        if category_amount < min_item_amount:
            unassigned += category_amount
            continue

        category_plan, leftover = _allocate_category_amount(
            category=category["category"],
            amount=category_amount,
            holdings=holdings,
            target_total=target_total,
            advice_style=advice_style,
            opportunity=opportunity,
            watch_candidates=watch_by_category.get(category["category"], []),
            risk_manager=risk_manager,
            min_item_amount=min_item_amount,
        )
        rows.extend(category_plan)
        unassigned += leftover

    if remaining > 0:
        unassigned += remaining
    rows.sort(key=lambda row: (row["type"] == "待选标的", -row["amount"]))
    return rows, unassigned


def _allocate_category_amount(
    category,
    amount,
    holdings,
    target_total,
    advice_style,
    opportunity,
    watch_candidates,
    risk_manager,
    min_item_amount,
):
    existing = [h for h in holdings if classify_fund(h.get("name", "")) == category]
    single_cap = risk_manager.single_fund_cap()
    fund_caps = risk_manager.fund_caps()
    candidates = []
    for holding in existing:
        code = str(holding.get("code", ""))
        current_amount = _money_value(holding.get("amount"))
        cap_pct = _money_value(fund_caps.get(code), single_cap) if fund_caps.get(code) else single_cap
        room = max(0.0, target_total * cap_pct / 100 - current_amount)
        if room < min_item_amount:
            continue
        opp = opportunity.get(code, {})
        # Allocation weight from ledger facts only (drawdown / room / loss), not composite rank.
        drawdown_pp = _money_value(opp.get("drawdown_pp") if opp.get("drawdown_pp") is not None else opp.get("score"))
        score = 1.0 + drawdown_pp / 10
        if _money_value(holding.get("profit_pct")) < 0:
            score += abs(_money_value(holding.get("profit_pct"))) / 20
        candidates.append({
            "kind": "补已有持仓",
            "code": code,
            "name": holding.get("name", "") or code,
            "room": room,
            "score": max(1.0, score),
            "reason": _existing_reason(holding, opp, category),
        })

    settings = STYLE_SETTINGS[advice_style]
    for watch in watch_candidates:
        cap = target_total * settings["new_fund_cap_pct"] / 100
        if cap < min_item_amount:
            continue
        # Weight is pure arithmetic (equal weight when no local score). Not a buy rank.
        weight = _money_value(watch.get("score"))
        if weight <= 0:
            weight = 20.0  # equal share among watch candidates
        candidates.append({
            "kind": "新建仓候选",
            "code": watch.get("code", ""),
            "name": watch.get("name", "") or watch.get("code", "") or category + "候选",
            "room": cap,
            "score": max(1.0, weight / 20),
            "reason": _watch_reason(watch, category),
        })

    if not candidates:
        return [_placeholder_row(category, amount, advice_style)], 0.0

    allocated = _weighted_allocate(candidates, amount, min_item_amount)
    rows = []
    used = 0.0
    for candidate, value in allocated:
        if value < min_item_amount:
            continue
        first_amount, schedule = _execution_schedule(value, candidate["kind"], category, advice_style)
        rows.append({
            "type": candidate["kind"],
            "category": category,
            "code": candidate["code"],
            "name": candidate["name"],
            "amount": _round_money(value),
            "first_amount": _round_money(first_amount),
            "schedule": schedule,
            "reason": candidate["reason"],
            "risk_note": "新增后仍需复查单只占比、同类资产占比和交易费用；本方案不会自动下单。",
        })
        used += value
    leftover = max(0.0, amount - used)
    return rows, leftover


def _weighted_allocate(candidates, amount, min_item_amount):
    remaining = amount
    buckets = [
        {"candidate": candidate, "room": _money_value(candidate.get("room")), "allocated": 0.0}
        for candidate in candidates
    ]
    active = [bucket for bucket in buckets if bucket["room"] >= min_item_amount]
    while active and remaining >= min_item_amount:
        total_score = sum(bucket["candidate"]["score"] for bucket in active)
        next_active = []
        distributed = 0.0
        for bucket in active:
            candidate = bucket["candidate"]
            share = remaining * candidate["score"] / total_score if total_score > 0 else remaining / len(active)
            value = min(bucket["room"], share)
            if value >= min_item_amount:
                bucket["allocated"] += value
                distributed += value
                bucket["room"] -= value
            if bucket["room"] >= min_item_amount:
                next_active.append(bucket)
        if distributed <= 0:
            break
        remaining -= distributed
        active = next_active
    return [
        (bucket["candidate"], bucket["allocated"])
        for bucket in buckets
        if bucket["allocated"] >= min_item_amount
    ]


def _execution_schedule(amount, kind, category, advice_style):
    settings = STYLE_SETTINGS[advice_style]
    first_pct = settings["first_pct"]
    if category == "债券" and kind != "新建仓候选":
        first_pct = min(80, first_pct + 25)
    if kind == "新建仓候选":
        first_pct = max(20, first_pct - 10)
    first_amount = _round_money(amount * first_pct / 100)
    rest = max(0.0, amount - first_amount)
    if rest <= 0:
        return first_amount, "算术：可一次投入（是否买入由远程 AI 判断）"
    months = settings["months"]
    per_period = _round_money(rest / months)
    if kind == "补已有持仓":
        return first_amount, (
            f"算术：首笔 {first_amount:,.0f} 元，剩余约 {per_period:,.0f} 元 × {months} 期"
            "（是否补仓由远程 AI 判断）"
        )
    return first_amount, (
        f"算术：首笔 {first_amount:,.0f} 元，剩余约 {per_period:,.0f} 元 × {months} 期"
        "（是否建仓由远程 AI 判断）"
    )


def _category_rows(target, current_by_category, target_total):
    rows = []
    for category, target_pct in target.items():
        current_amount = current_by_category.get(category, 0.0)
        target_amount = target_total * target_pct / 100
        deficit = max(0.0, target_amount - current_amount)
        rows.append({
            "category": category,
            "current_amount": _round_money(current_amount),
            "target_pct": target_pct,
            "target_amount": _round_money(target_amount),
            "deficit_amount": _round_money(deficit),
            "current_pct": round(current_amount / target_total * 100, 1) if target_total > 0 else 0,
        })
    rows.sort(key=lambda row: row["deficit_amount"], reverse=True)
    return rows


def _current_by_category(holdings):
    result = {}
    for holding in holdings or []:
        category = classify_fund(holding.get("name", ""))
        result[category] = result.get(category, 0.0) + _money_value(holding.get("amount"))
    return result


def _watch_by_category(watch_candidates):
    result = {}
    for item in watch_candidates or []:
        name = item.get("name", "")
        category = classify_fund(name)
        if _is_watch_candidate_usable(item):
            result.setdefault(category, []).append(item)
    for items in result.values():
        # Prefer deeper drawdown facts if present; otherwise keep input order.
        items.sort(
            key=lambda row: (
                abs(_money_value(row.get("max_drawdown") or row.get("drawdown") or 0)),
                _money_value(row.get("score")),
            ),
            reverse=True,
        )
    return result


def _is_watch_candidate_usable(item):
    """Watchlist entry is usable if it has a fund code.

    v6.3: no local score gate — observation list is user intent, not a ranked
    recommendation engine. Explicit sell-ish labels still exclude an item.
    """
    code = str((item or {}).get("code") or "").strip()
    if not code:
        return False
    action = str((item or {}).get("action") or "")
    if any(word in action for word in ["不推荐", "止损", "换仓"]):
        return False
    return True


def _existing_reason(holding, opportunity, category):
    bits = [category + "当前目标缺口需要补足"]
    if opportunity:
        bits.append("机会雷达提示：" + "、".join(opportunity.get("signals", [])))
    else:
        bits.append("已有持仓可直接承接新增资金，执行成本和跟踪成本更低")
    profit_pct = _money_value(holding.get("profit_pct"))
    if profit_pct < 0:
        bits.append(f"当前浮亏 {profit_pct:.1f}%，适合分批而非一次性补满")
    return "；".join(bits)


def _watch_reason(item, category):
    bits = [category + "目标缺口暂无足够已有持仓，使用观察列表候选（算术分拆，非买卖结论）"]
    if item.get("reason"):
        bits.append("加入原因：" + str(item.get("reason")))
    if item.get("note"):
        bits.append("备注：" + str(item.get("note")))
    if item.get("max_drawdown") is not None:
        bits.append("记录回撤：" + str(item.get("max_drawdown")))
    return "；".join(bits)


def _placeholder_row(category, amount, advice_style):
    settings = STYLE_SETTINGS[advice_style]
    months = settings["months"]
    return {
        "type": "待选标的",
        "category": category,
        "code": "",
        "name": category + "待选基金",
        "amount": _round_money(amount),
        "first_amount": 0,
        "schedule": f"先不买入；选定标的后再分 {months} 期执行",
        "reason": category + "存在目标配置缺口，但当前持仓和观察列表里没有合适标的。",
        "risk_note": "先去基金研究或行业扫描选择标的，再回到资金配置助理复算。",
    }


def _style_reserve_reason(advice_style):
    if advice_style == "保守":
        return "保守风格优先保留现金，等待更明确回撤。"
    if advice_style == "激进":
        return "激进风格仍保留少量现金，避免一次性打满。"
    return "平衡风格保留一部分资金，用于后续回撤补仓。"


def _summary(deployable, planned_amount, reserve_amount, advice_style, capital_mode):
    if deployable <= 0:
        if capital_mode == CAPITAL_MODE_TARGET_TOTAL:
            return "输入的最终总资产不高于当前持仓，本次没有新增资金可配置。"
        return "请输入大于 0 的新增资金后生成配置方案。"
    return (
        f"{advice_style}风格下，按本地算术规划可投入约 {planned_amount:,.0f} 元，"
        f"暂留约 {reserve_amount:,.0f} 元（现金缓冲/待选）。是否真正买入由远程 AI 判断。"
    )


def _normalize_style(value):
    text = str(value or "平衡").strip()
    aliases = {"稳健": "保守", "谨慎": "保守", "默认": "平衡", "进取": "激进"}
    text = aliases.get(text, text)
    return text if text in STYLE_SETTINGS else "平衡"


def _money_value(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _round_money(value):
    return round(_money_value(value), 2)
