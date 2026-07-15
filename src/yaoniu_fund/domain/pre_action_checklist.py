"""
Pre-action discipline checklist.

Before a buy / add / sell, compose the existing checks (risk budget, category
exposure, tracked plan, sell discipline) into a short checklist so the decision
follows rules rather than impulse. Pure local calculation; it never trades.
"""

from yaoniu_fund.domain.portfolio_rebalancer import classify_fund
from yaoniu_fund.domain.risk_budget import RiskBudgetManager
from yaoniu_fund.domain.sell_discipline import SellDisciplineConfig, build_sell_discipline

PASS = "pass"
WARN = "warn"
INFO = "info"


def build_pre_action_checklist(
    action_type,
    fund_code,
    fund_name,
    amount,
    portfolio_value,
    plans=None,
    snapshots=None,
    budget_manager=None,
    sell_config=None,
):
    action_type = action_type if action_type in ("买入", "补仓", "卖出") else "买入"
    fund_code = str(fund_code or "").strip()
    amount = _to_float(amount)
    portfolio_value = portfolio_value or {}
    holdings = portfolio_value.get("holdings", []) or []
    total = _to_float(portfolio_value.get("total_value"))
    budget_manager = budget_manager or RiskBudgetManager()

    current_amount = sum(_to_float(h.get("amount")) for h in holdings if str(h.get("code", "")) == fund_code)
    name = fund_name or next((h.get("name") for h in holdings if str(h.get("code", "")) == fund_code), fund_code)

    items = []
    if action_type in ("买入", "补仓"):
        items.append(_single_cap_check(fund_code, current_amount, amount, total, budget_manager))
        items.append(_category_check(name, holdings, amount, total))
        items.append(_plan_check(action_type, fund_code, plans))
    else:
        items.append(_sell_discipline_check(fund_code, holdings, snapshots, sell_config))
        items.append(_plan_check(action_type, fund_code, plans))

    warn_count = sum(1 for it in items if it["status"] == WARN)
    if warn_count == 0:
        verdict = "纪律事实：本次" + action_type + "未触发本地仓位/纪律红线；是否执行仍由远程 AI 与你决定。"
    else:
        verdict = (
            "纪律事实：本次"
            + action_type
            + "有 "
            + str(warn_count)
            + " 项本地提醒（非买卖结论）；是否执行请结合远程 AI。"
        )
    return {
        "action_type": action_type,
        "fund_code": fund_code,
        "items": items,
        "warn_count": warn_count,
        "verdict": verdict,
    }


def _single_cap_check(fund_code, current_amount, amount, total, manager):
    new_total = total + amount
    projected = (current_amount + amount) / new_total * 100 if new_total > 0 else 0
    cap = manager.fund_caps().get(fund_code) or manager.single_fund_cap()
    cap = _to_float(cap, manager.single_fund_cap())
    if projected > cap:
        return _item("单只仓位上限", WARN, f"加仓后占比约 {projected:.1f}%，超过单只上限 {cap:.0f}%。")
    return _item("单只仓位上限", PASS, f"加仓后占比约 {projected:.1f}%，在单只上限 {cap:.0f}% 内。")


def _category_check(name, holdings, amount, total):
    category = classify_fund(name or "")
    cat_amount = sum(_to_float(h.get("amount")) for h in holdings if classify_fund(h.get("name", "")) == category)
    new_total = total + amount
    projected = (cat_amount + amount) / new_total * 100 if new_total > 0 else 0
    if projected >= 45:
        return _item("资产大类集中度", WARN, f"加仓后 {category} 占比约 {projected:.1f}%，集中度偏高。")
    return _item("资产大类集中度", INFO, f"加仓后 {category} 占比约 {projected:.1f}%。")


def _plan_check(action_type, fund_code, plans):
    plan = next(
        (
            p
            for p in (plans or [])
            if str(p.get("fund_code", "")) == fund_code and str(p.get("status", "")).lower() == "active"
        ),
        None,
    )
    if plan:
        return _item(
            "跟踪计划",
            INFO,
            "已有活跃 AI 计划："
            + str(plan.get("summary") or plan.get("decision_label", ""))
            + "，注意与本次操作是否一致。",
        )
    return _item("跟踪计划", INFO, "暂无该基金的跟踪计划，可在操作后保存一条计划便于后续复盘。")


def _sell_discipline_check(fund_code, holdings, snapshots, sell_config):
    sell_config = sell_config or SellDisciplineConfig()
    target = [h for h in holdings if str(h.get("code", "")) == fund_code]
    results = build_sell_discipline(target, snapshots=snapshots, config=sell_config)
    if results:
        labels = "、".join(s["label"] for s in results[0]["signals"])
        return _item("卖出纪律", PASS, "已触及" + labels + "，本次卖出符合纪律。")
    return _item("卖出纪律", WARN, "未触及任何止盈/止损/回撤纪律线，请确认是否为情绪化卖出。")


def _item(name, status, detail):
    return {"name": name, "status": status, "detail": detail}


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)
