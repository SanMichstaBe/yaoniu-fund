"""
Daily review workflow.

This module turns existing signals into a prioritized, user-processable action
list. It does not trade or mutate AI decision plans; it only records review
handling history.
"""

import hashlib
from datetime import datetime

from yaoniu_fund.application.decision_plan_manager import build_review_workbench
from yaoniu_fund.infrastructure.storage.json_store import DataFileError, load_json_file, update_json_file

DATA_SCOPE = "本清单用于复盘排序和处理留痕；不自动交易，不修改基金计划。"

PRIORITY_LABELS = {
    "high": "高",
    "medium": "中",
    "low": "低",
}


class ReviewWorkflowManager:
    def __init__(self, path="review_workflow_history.json"):
        self.path = path
        self.data = self._load()

    def _load(self):
        data = load_json_file(self.path, {"records": []}, strict=True)
        if not isinstance(data, dict) or not isinstance(data.get("records"), list):
            raise DataFileError(self.path, "复盘处理记录结构无效")
        return data

    def _save(self):
        local = list(self.data.get("records", []))

        def merge(current):
            if not isinstance(current, dict) or not isinstance(current.get("records"), list):
                raise DataFileError(self.path, "复盘处理记录结构无效")
            order = []
            by_id = {}
            for record in current["records"] + local:
                record_id = str(record.get("id") or "")
                if record_id not in by_id:
                    order.append(record_id)
                by_id[record_id] = record
            return {**current, **self.data, "records": [by_id[key] for key in order][-500:]}

        self.data = update_json_file(self.path, {"records": []}, merge, strict=True)

    def list_records(self, limit=100):
        self.data = self._load()
        return list(self.data.get("records", []))[-limit:]

    def mark_done(self, item, note=""):
        self.data = self._load()
        item = item or {}
        item_id = str(item.get("id", "")).strip()
        if not item_id:
            return None
        today = _today()
        for record in self.data.get("records", []):
            if record.get("item_id") == item_id and str(record.get("handled_at", "")).startswith(today):
                record["note"] = str(note or "").strip()
                record["handled_at"] = _now()
                self._save()
                return record
        record = self._new_record(item, "done", note=note)
        self._append_record(record)
        return record

    def mark_snoozed(self, item, until_date, note=""):
        self.data = self._load()
        item = item or {}
        item_id = str(item.get("id", "")).strip()
        if not item_id:
            return None
        record = self._new_record(item, "snoozed", note=note)
        record["snoozed_until"] = str(until_date or "").strip()
        self._append_record(record)
        return record

    def _new_record(self, item, status, note=""):
        return {
            "id": _stable_id(status, str(item.get("id", "")), _now()),
            "item_id": str(item.get("id", "")).strip(),
            "handled_at": _now(),
            "status": status,
            "note": str(note or "").strip(),
            "title": str(item.get("title", "")),
            "priority": str(item.get("priority", "")),
            "source": str(item.get("source", "")),
            "fund_code": str(item.get("fund_code", "")),
            "fund_name": str(item.get("fund_name", "")),
        }

    def _append_record(self, record):
        self.data.setdefault("records", []).append(record)
        if len(self.data["records"]) > 500:
            self.data["records"] = self.data["records"][-500:]
        self._save()


def build_review_workflow(
    portfolio_value,
    decision_plans=None,
    notifications=None,
    rebalance_plan=None,
    raw_portfolio=None,
    history_records=None,
):
    portfolio_value = portfolio_value or {}
    items = []
    items.extend(_decision_plan_items(decision_plans, portfolio_value))
    items.extend(_notification_items(notifications))
    items.extend(_concentration_items(portfolio_value))
    items.extend(_sell_discipline_items(portfolio_value))
    items.extend(_rebalance_items(rebalance_plan, portfolio_value))
    items.extend(_dca_items(portfolio_value, raw_portfolio))

    items = _dedupe_items(items)
    handled = _handled_today(history_records)
    snoozed = _active_snoozes(history_records)
    visible = []
    for item in items:
        record = handled.get(item["id"])
        if record:
            item["status"] = "done"
            item["handled_at"] = record.get("handled_at", "")
            item["handled_note"] = record.get("note", "")
            visible.append(item)
            continue
        # Items snoozed to a future date stay hidden until that date arrives.
        if item["id"] in snoozed:
            continue
        item["status"] = "pending"
        visible.append(item)
    items = visible

    items.sort(key=_sort_key)
    summary = _summary(items)
    return {
        "generated_at": _now(),
        "summary": summary,
        "items": items,
        "data_scope": DATA_SCOPE,
    }


def workflow_item_rows(items):
    rows = []
    for item in items or []:
        rows.append(
            {
                "优先级": PRIORITY_LABELS.get(item.get("priority"), item.get("priority", "")),
                "状态": "已处理" if item.get("status") == "done" else "待处理",
                "来源": item.get("source_label", ""),
                "事项": item.get("title", ""),
                "处理提示": item.get("action", ""),
                "基金": _fund_text(item),
            }
        )
    return rows


def _decision_plan_items(decision_plans, portfolio_value):
    workbench = build_review_workbench(decision_plans or [], portfolio_value)
    items = []
    for item in workbench.get("items", []) or []:
        priority = item.get("priority")
        if priority not in ["high", "medium"]:
            continue
        is_missing = "未在当前持仓中" in str(item.get("state", ""))
        action = "到 AI 计划页处理：标记已处理 / 延后 / 调整复盘线（流程提示，非买卖结论）。"
        if is_missing:
            action = "核对计划是否已卖出或代码变更；必要时完成或删除计划（流程提示）。"
        items.append(
            _item(
                "decision_plan",
                item.get("plan_id", ""),
                "AI计划",
                priority,
                item.get("fund_code", ""),
                item.get("fund_name", ""),
                item.get("state", ""),
                action,
                "触发条件：" + str(item.get("next_trigger", "") or "-"),
            )
        )
    return items


def _notification_items(notifications):
    items = []
    for alert in notifications or []:
        if alert.get("read"):
            continue
        priority = alert.get("priority", "normal")
        priority = "high" if priority == "high" else ("medium" if priority in ["medium", "normal"] else "low")
        items.append(
            _item(
                "notification",
                alert.get("id", ""),
                "系统提醒",
                priority,
                alert.get("fund_code", ""),
                alert.get("fund_name", ""),
                str(alert.get("type", "提醒")) + "：" + str(alert.get("message", ""))[:80],
                "到系统提醒查看详情并标记已读（流程提示）。",
                "生成时间：" + str(alert.get("created_at", "")),
            )
        )
    return items


def _concentration_items(portfolio_value):
    # Driven by the user's risk budgets (single fund / category / theme).
    # With default config this is just the single-fund >25% rule as before.
    from yaoniu_fund.domain.risk_budget import build_budget_check

    items = []
    for breach in build_budget_check(portfolio_value.get("holdings", []) or [], portfolio_value.get("total_value")):
        priority = "high" if breach["over_pct"] >= 10 else "medium"
        title = (
            breach["dimension_label"]
            + "「"
            + breach["name"]
            + "」组合占比约 "
            + _fmt_pct(breach["current_pct"])
            + "，超过预算上限 "
            + _fmt_pct(breach["limit_pct"])
            + "。"
        )
        items.append(
            _item(
                "concentration",
                breach["dimension"] + "::" + str(breach["key"]),
                "仓位",
                priority,
                breach["fund_code"],
                breach["name"],
                title,
                "仓位超预算事实；是否减仓/暂停定投请到操作台让远程 AI 判断。",
                "超出上限约 " + _fmt_pct(breach["over_pct"]),
            )
        )
    return items


def _sell_discipline_items(portfolio_value):
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager
    from yaoniu_fund.domain.sell_discipline import build_sell_discipline

    snapshots = PortfolioSnapshotManager().list_snapshots()
    items = []
    for result in build_sell_discipline(portfolio_value.get("holdings", []) or [], snapshots=snapshots):
        signal_labels = "、".join(s["label"] for s in result["signals"])
        detail = "；".join(s["detail"] for s in result["signals"])
        items.append(
            _item(
                "sell",
                result["code"],
                "卖出纪律",
                result["priority"],
                result["code"],
                result["name"],
                "触及" + signal_labels + "（当前收益 " + _fmt_pct(result["current_profit_pct"]) + "）",
                result["action"],
                detail,
            )
        )
    return items


def _rebalance_items(rebalance_plan, portfolio_value):
    if not rebalance_plan:
        return []
    total_value = _to_float(portfolio_value.get("total_value"))
    min_trade = _to_float(rebalance_plan.get("min_trade_amount"), 500)
    items = []
    for row in rebalance_plan.get("rows", []) or []:
        amount = abs(_to_float(row.get("建议金额")))
        deviation = abs(_to_float(row.get("偏离")))
        if amount < min_trade:
            continue
        if deviation < 8 and (total_value <= 0 or amount / total_value < 0.08):
            continue
        priority = "high" if deviation >= 15 else "medium"
        direction = str(row.get("建议动作", "复盘"))
        category = str(row.get("资产类别", "资产类别"))
        items.append(
            _item(
                "rebalance",
                category,
                "再平衡",
                priority,
                "",
                category,
                "资产类别偏离目标约 " + _fmt_pct(row.get("偏离")) + "（算术事实）。",
                "目标差额方向「"
                + direction
                + "」"
                + category
                + "约 "
                + _fmt_money(amount)
                + "；是否调仓由远程 AI 判断。",
                "目标占比 " + _fmt_pct(row.get("目标占比")) + "，当前占比 " + _fmt_pct(row.get("当前占比")),
            )
        )
    return items


def _dca_items(portfolio_value, raw_portfolio):
    holding_by_code = {str(item.get("code", "")): item for item in portfolio_value.get("holdings", []) or []}
    raw_portfolio = raw_portfolio or {}
    items = []
    if isinstance(raw_portfolio, dict):
        source_items = raw_portfolio.items()
    elif isinstance(raw_portfolio, list):
        source_items = [
            (str(raw.get("code") or ""), raw)
            for raw in raw_portfolio
            if isinstance(raw, dict) and str(raw.get("status") or "open") != "closed"
        ]
    else:
        source_items = []
    for code, raw in source_items:
        plan = (raw or {}).get("dca_plan") or {}
        if not plan or not plan.get("enabled"):
            continue
        holding = holding_by_code.get(str(code), {})
        weight = _to_float(holding.get("portfolio_weight_pct"))
        profit_pct = _to_float(holding.get("profit_pct"))
        if weight >= 25:
            title = "启用定投且单只仓位 ≥25%（事实）。"
            priority = "high"
            action = "定投+高仓位事实；是否降额/暂停请到操作台让远程 AI 判断。"
        elif profit_pct >= 20:
            title = "启用定投且收益 ≥20%（事实）。"
            priority = "medium"
            action = "定投+较高收益事实；是否调整节奏/止盈线请到操作台让远程 AI 判断。"
        else:
            continue
        items.append(
            _item(
                "dca",
                str(code),
                "定投",
                priority,
                code,
                holding.get("name") or raw.get("name", ""),
                title,
                action,
                "收益率 " + _fmt_pct(profit_pct) + "，组合占比 " + _fmt_pct(weight),
            )
        )
    return items


def _item(source, source_id, source_label, priority, fund_code, fund_name, title, action, reason):
    source = str(source or "")
    source_id = str(source_id or "")
    return {
        "id": _stable_id(source, source_id, title),
        "source": source,
        "source_id": source_id,
        "source_label": source_label,
        "priority": priority,
        "fund_code": str(fund_code or ""),
        "fund_name": str(fund_name or ""),
        "title": str(title or ""),
        "action": str(action or ""),
        "reason": str(reason or ""),
    }


def _dedupe_items(items):
    result = []
    seen = set()
    for item in items:
        key = item.get("id")
        if key in seen:
            continue
        result.append(item)
        seen.add(key)
    return result


def _handled_today(history_records):
    today = _today()
    handled = {}
    for record in history_records or []:
        if record.get("status") == "done" and str(record.get("handled_at", "")).startswith(today):
            handled[record.get("item_id")] = record
    return handled


def _active_snoozes(history_records):
    """Return {item_id: snoozed_until} for items whose latest snooze is still in the future.

    The most recent snooze record wins (records are stored in append order), so a
    re-snooze to a sooner date correctly overrides an earlier, longer snooze.
    """
    today = _today()
    latest = {}
    for record in history_records or []:
        if record.get("status") != "snoozed":
            continue
        until = str(record.get("snoozed_until", ""))
        if not until:
            continue
        latest[record.get("item_id")] = until
    return {item_id: until for item_id, until in latest.items() if until > today}


# Maps a derived (non-plan) action item to manual AI-plan arguments. Sources
# without a fund code (e.g. category-level rebalance) cannot become a plan.
SOURCE_PLAN_MAP = {
    "concentration": ("hold", "position_weight_gte", 25.0),
    "dca": ("dca", "position_weight_gte", 25.0),
    "news": ("hold", "profit_pct_lte", -10.0),
}


def item_to_manual_plan_args(item):
    item = item or {}
    source = str(item.get("source", ""))
    fund_code = str(item.get("fund_code", "")).strip()
    if source not in SOURCE_PLAN_MAP or not fund_code:
        return None
    plan_type, trigger_metric, trigger_value = SOURCE_PLAN_MAP[source]
    action = str(item.get("action", "")).strip()
    return {
        "fund_code": fund_code,
        "fund_name": str(item.get("fund_name", "")) or ("基金" + fund_code),
        "plan_type": plan_type,
        "summary": str(item.get("title", "")) or "今日行动转入的复盘计划",
        "trigger_metric": trigger_metric,
        "trigger_value": trigger_value,
        "action_plan": [action] if action else None,
    }


def _summary(items):
    pending = [item for item in items if item.get("status") != "done"]
    done = [item for item in items if item.get("status") == "done"]
    high = [item for item in pending if item.get("priority") == "high"]
    medium = [item for item in pending if item.get("priority") == "medium"]
    low = [item for item in pending if item.get("priority") == "low"]
    if high:
        headline = "今天优先处理 " + str(len(high)) + " 个高优先级事项。"
    elif medium:
        headline = "今天有 " + str(len(medium)) + " 个中优先级事项需要复盘。"
    elif pending:
        headline = "今天只有低优先级观察事项。"
    else:
        headline = "今天暂无待处理行动事项。"
    return {
        "total": len(items),
        "pending": len(pending),
        "done": len(done),
        "high": len(high),
        "medium": len(medium),
        "low": len(low),
        "headline": headline,
    }


def _sort_key(item):
    status_rank = 1 if item.get("status") == "done" else 0
    priority_rank = {"high": 0, "medium": 1, "low": 2}.get(item.get("priority"), 3)
    return (status_rank, priority_rank, item.get("source_label", ""), item.get("fund_code", ""))


def _stable_id(*parts):
    text = "|".join(str(part or "") for part in parts)
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:16]


def _fund_text(item):
    code = str(item.get("fund_code", ""))
    name = str(item.get("fund_name", ""))
    if code and name:
        return name + " (" + code + ")"
    return name or code or "-"


def _fmt_pct(value):
    return f"{_to_float(value):.1f}%"


def _fmt_money(value):
    return f"{_to_float(value):,.0f} 元"


def _to_float(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
