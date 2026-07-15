"""
AI decision plan tracking.

The plan manager stores AI-generated holding/buying advice as local follow-up
plans and evaluates them against the current portfolio to create review alerts.
"""

import uuid
from datetime import datetime, timedelta

from yaoniu_fund.infrastructure.storage.json_store import DataFileError, load_json_file, update_json_file

PLAN_TYPE_LABELS = {
    "take_profit": "止盈计划",
    "buy": "建仓/补仓计划",
    "dca": "定投调整计划",
    "hold": "观察计划",
}


# 今日决策单的动作类型 -> 决策计划类型
ACTION_KIND_TO_PLAN = {
    "stop_loss": "hold",
    "take_profit": "take_profit",
    "drawdown": "take_profit",
    "add": "buy",
    "dca": "dca",
    "buy_new": "buy",
    "watch_candidate": "hold",
    "hold": "hold",
}


TRIGGER_LABELS = {
    "profit_pct_gte": "收益率达到",
    "profit_pct_lte": "收益率低于",
    "profit_drawdown_gte": "盈利回撤达到",
    "position_weight_gte": "组合占比达到",
}


class DecisionPlanManager:
    def __init__(self, path="ai_decision_plans.json"):
        self.path = path
        self._deleted_ids = set()
        self.data = self._load()

    def _load(self):
        data = load_json_file(self.path, {"plans": []}, strict=True)
        if not isinstance(data, dict) or not isinstance(data.get("plans"), list):
            raise DataFileError(self.path, "AI 决策计划结构无效")
        return data

    def _save(self):
        local_plans = list(self.data.get("plans", []))
        deleted_ids = set(self._deleted_ids)

        def merge(current):
            if not isinstance(current, dict) or not isinstance(current.get("plans"), list):
                raise DataFileError(self.path, "AI 决策计划结构无效")
            merged = []
            by_id = {}
            for plan in current.get("plans", []) + local_plans:
                plan_id = str((plan or {}).get("id") or "")
                if not plan_id or plan_id in deleted_ids:
                    continue
                if plan_id not in by_id:
                    merged.append(plan_id)
                by_id[plan_id] = plan
            return {**current, **self.data, "plans": [by_id[plan_id] for plan_id in merged]}

        self.data = update_json_file(self.path, {"plans": []}, merge, strict=True)
        self._deleted_ids.clear()

    def list_plans(self, include_inactive=True):
        self.data = self._load()
        plans = list(self.data.get("plans", []))
        if include_inactive:
            return plans
        return [plan for plan in plans if plan.get("status", "active") == "active"]

    def add_plan_from_advice(self, advice, holding_context, question=""):
        self.data = self._load()
        advice = advice or {}
        holding_context = holding_context or {}
        holding = holding_context.get("holding") or {}
        portfolio_summary = holding_context.get("portfolio_summary") or {}

        fund_code = str(holding.get("code", "")).strip()
        if not fund_code:
            return None

        plan_type = infer_plan_type(advice.get("decision_label"), question)
        profit_pct = _to_float(holding.get("profit_pct"))
        weight_pct = _to_float(holding.get("portfolio_weight_pct"))
        total_value = _to_float(portfolio_summary.get("total_value"))
        current_amount = _to_float(holding.get("amount"))
        now = _now()

        plan = {
            "id": now.replace("-", "").replace(":", "").replace(" ", "") + "-" + uuid.uuid4().hex[:8],
            "fund_code": fund_code,
            "fund_name": str(holding.get("name") or ("基金" + fund_code)),
            "plan_type": plan_type,
            "decision_label": str(advice.get("decision_label", "观察")),
            "question": str(question or "").strip(),
            "summary": str(advice.get("summary", "")),
            "action_plan": _list_of_strings(advice.get("action_plan", []))[:6],
            "advice_style": str(advice.get("advice_style") or holding_context.get("advice_style") or "平衡"),
            "status": "active",
            "created_at": now,
            "updated_at": now,
            "last_checked_at": "",
            "last_triggered_at": "",
            "last_handled_at": "",
            "last_handled_action": "",
            "last_handled_note": "",
            "handled_records": [],
            "snoozed_until": "",
            "processed_trigger_signature": "",
            "snapshot": {
                "profit_pct": round(profit_pct, 2),
                "portfolio_weight_pct": round(weight_pct, 2),
                "amount": round(current_amount, 2),
                "total_value": round(total_value, 2),
            },
            "tracking": {
                "peak_profit_pct": round(max(profit_pct, 0), 2),
            },
            "triggers": build_default_triggers(plan_type, profit_pct, weight_pct),
        }
        self.data.setdefault("plans", []).append(plan)
        self._save()
        return plan

    def add_manual_plan(
        self,
        fund_code,
        fund_name,
        plan_type,
        summary,
        trigger_metric,
        trigger_value,
        action_plan=None,
    ):
        self.data = self._load()
        fund_code = str(fund_code or "").strip()
        if not fund_code:
            return None
        plan_type = plan_type if plan_type in PLAN_TYPE_LABELS else "hold"
        now = _now()
        plan = {
            "id": now.replace("-", "").replace(":", "").replace(" ", "") + "-" + uuid.uuid4().hex[:8],
            "fund_code": fund_code,
            "fund_name": str(fund_name or ("基金" + fund_code)),
            "plan_type": plan_type,
            "decision_label": PLAN_TYPE_LABELS.get(plan_type, "观察计划"),
            "question": "",
            "summary": str(summary or PLAN_TYPE_LABELS.get(plan_type, "复盘计划")),
            "action_plan": _list_of_strings(action_plan or []),
            "advice_style": "手动",
            "status": "active",
            "created_at": now,
            "updated_at": now,
            "last_checked_at": "",
            "last_triggered_at": "",
            "last_handled_at": "",
            "last_handled_action": "",
            "last_handled_note": "",
            "handled_records": [],
            "snoozed_until": "",
            "processed_trigger_signature": "",
            "snapshot": {},
            "tracking": {"peak_profit_pct": 0},
            "triggers": [
                {
                    "metric": trigger_metric,
                    "operator": ">=" if trigger_metric != "profit_pct_lte" else "<=",
                    "value": float(trigger_value),
                    "enabled": True,
                }
            ],
        }
        self.data.setdefault("plans", []).append(plan)
        self._save()
        return plan

    def add_plan_from_action(self, action):
        """从今日决策单的一条行动一键创建跟踪计划。

        复用 build_default_triggers 的多触发默认值；同一基金同类型已有进行中的计划时
        不重复添加（返回 None），避免决策单反复点击堆叠重复计划。
        """
        self.data = self._load()
        action = action or {}
        code = str(action.get("code", "")).strip()
        if not code:
            return None
        plan_type = ACTION_KIND_TO_PLAN.get(action.get("kind"), "hold")
        for existing in self.data.get("plans", []) or []:
            if (
                existing.get("status", "active") == "active"
                and str(existing.get("fund_code", "")).strip() == code
                and existing.get("plan_type") == plan_type
            ):
                return None
        name = action.get("name") or ("基金" + code)
        profit_pct = _to_float(action.get("profit_pct"))
        summary = (action.get("kind_label", "") + "：" + name + " — " + action.get("headline", "")).strip("：")
        action_plan = _list_of_strings([action.get("amount_text"), action.get("reason"), action.get("risk_note")])
        now = _now()
        plan = {
            "id": now.replace("-", "").replace(":", "").replace(" ", "") + "-" + uuid.uuid4().hex[:8],
            "fund_code": code,
            "fund_name": str(name),
            "plan_type": plan_type,
            "decision_label": PLAN_TYPE_LABELS.get(plan_type, "观察计划"),
            "question": "",
            "summary": str(summary or PLAN_TYPE_LABELS.get(plan_type, "复盘计划")),
            "action_plan": action_plan,
            "advice_style": "决策单",
            "status": "active",
            "created_at": now,
            "updated_at": now,
            "last_checked_at": "",
            "last_triggered_at": "",
            "last_handled_at": "",
            "last_handled_action": "",
            "last_handled_note": "",
            "handled_records": [],
            "snoozed_until": "",
            "processed_trigger_signature": "",
            "snapshot": {},
            "tracking": {"peak_profit_pct": 0},
            "triggers": build_default_triggers(plan_type, profit_pct, 0),
        }
        self.data.setdefault("plans", []).append(plan)
        self._save()
        return plan

    def set_status(self, plan_id, status):
        self.data = self._load()
        if status not in ["active", "paused", "completed"]:
            return False
        for plan in self.data.get("plans", []):
            if plan.get("id") == plan_id:
                plan["status"] = status
                plan["updated_at"] = _now()
                self._save()
                return True
        return False

    def delete_plan(self, plan_id):
        self.data = self._load()
        before = len(self.data.get("plans", []))
        self.data["plans"] = [plan for plan in self.data.get("plans", []) if plan.get("id") != plan_id]
        deleted = len(self.data["plans"]) != before
        if deleted:
            self._deleted_ids.add(str(plan_id))
            self._save()
        return deleted

    def mark_processed(self, plan_id, note="", portfolio_value=None):
        return self._record_handling(plan_id, "processed", note, portfolio_value)

    def snooze_plan(self, plan_id, days=7, note="", portfolio_value=None):
        try:
            days = max(1, int(days))
        except (TypeError, ValueError):
            days = 7
        return self._record_handling(plan_id, "snoozed", note, portfolio_value, snooze_days=days)

    def update_trigger_value(self, plan_id, trigger_index, value, note="", portfolio_value=None):
        self.data = self._load()
        plan = self._find_plan(plan_id)
        if not plan:
            return False
        triggers = plan.get("triggers", []) or []
        try:
            trigger_index = int(trigger_index)
        except (TypeError, ValueError):
            return False
        if trigger_index < 0 or trigger_index >= len(triggers):
            return False
        old_value = _to_float(triggers[trigger_index].get("value"))
        triggers[trigger_index]["value"] = round(_to_float(value), 2)
        triggers[trigger_index]["enabled"] = True
        plan["triggers"] = triggers
        plan["updated_at"] = _now()
        plan["processed_trigger_signature"] = ""
        detail = "复盘线从 " + _fmt_pct(old_value) + " 调整到 " + _fmt_pct(triggers[trigger_index]["value"])
        if note:
            detail += "；" + str(note).strip()
        self._append_handling_record(plan, "adjusted_trigger", detail, portfolio_value, triggers[trigger_index])
        self._save()
        return True

    def evaluate(self, portfolio_value):
        alerts = evaluate_decision_plans(self.list_plans(include_inactive=False), portfolio_value)
        plan_by_id = {plan.get("id"): plan for plan in self.data.get("plans", [])}
        changed = False
        now = _now()
        for alert in alerts:
            details = alert.get("details") or {}
            plan = plan_by_id.get(details.get("plan_id"))
            if not plan:
                continue
            plan["last_checked_at"] = now
            plan["last_triggered_at"] = now
            if "peak_profit_pct" in details:
                plan.setdefault("tracking", {})["peak_profit_pct"] = details["peak_profit_pct"]
            changed = True
        for plan in self.data.get("plans", []):
            if plan.get("status", "active") == "active":
                plan["last_checked_at"] = now
                changed = True
        if changed:
            self._save()
        return alerts

    def _find_plan(self, plan_id):
        for plan in self.data.get("plans", []):
            if plan.get("id") == plan_id:
                return plan
        return None

    def _record_handling(self, plan_id, action, note="", portfolio_value=None, snooze_days=0):
        self.data = self._load()
        plan = self._find_plan(plan_id)
        if not plan:
            return False
        trigger = _first_matching_trigger(plan, portfolio_value)
        if action == "snoozed":
            plan["snoozed_until"] = (datetime.now() + timedelta(days=snooze_days)).strftime("%Y-%m-%d")
            plan["processed_trigger_signature"] = ""
            plan["processed_signatures"] = []
        elif action == "processed":
            # 记录所有当前匹配的触发器签名，处理一次后所有命中条件都不再重复报警，
            # 直到某条件不再满足（evaluate 会自动清除）才允许重新提醒。
            matched = _all_matching_signatures(plan, portfolio_value)
            plan["processed_trigger_signature"] = _trigger_signature(trigger) if trigger else ""
            plan["processed_signatures"] = matched
            plan["snoozed_until"] = ""
        self._append_handling_record(plan, action, note, portfolio_value, trigger)
        plan["updated_at"] = _now()
        self._save()
        return True

    def _append_handling_record(self, plan, action, note="", portfolio_value=None, trigger=None):
        record = _build_handling_record(plan, action, note, portfolio_value, trigger)
        plan.setdefault("handled_records", []).append(record)
        plan["last_handled_at"] = record["handled_at"]
        plan["last_handled_action"] = action
        plan["last_handled_note"] = record.get("note", "")
        if len(plan["handled_records"]) > 30:
            plan["handled_records"] = plan["handled_records"][-30:]


def build_default_triggers(plan_type, profit_pct=0, weight_pct=0):
    profit_pct = _to_float(profit_pct)
    weight_pct = _to_float(weight_pct)
    triggers = []

    if plan_type == "take_profit":
        triggers.append(
            {"metric": "profit_pct_gte", "operator": ">=", "value": max(20, round(profit_pct + 5, 1)), "enabled": True}
        )
        if profit_pct > 0:
            triggers.append({"metric": "profit_drawdown_gte", "operator": ">=", "value": 8, "enabled": True})
        triggers.append(
            {"metric": "position_weight_gte", "operator": ">=", "value": max(25, round(weight_pct, 1)), "enabled": True}
        )
    elif plan_type == "buy":
        triggers.append(
            {"metric": "profit_pct_lte", "operator": "<=", "value": min(-8, round(profit_pct - 5, 1)), "enabled": True}
        )
        triggers.append({"metric": "position_weight_gte", "operator": ">=", "value": 25, "enabled": True})
    elif plan_type == "dca":
        triggers.append(
            {
                "metric": "position_weight_gte",
                "operator": ">=",
                "value": max(25, round(weight_pct + 3, 1)),
                "enabled": True,
            }
        )
        triggers.append(
            {"metric": "profit_pct_gte", "operator": ">=", "value": max(18, round(profit_pct + 5, 1)), "enabled": True}
        )
    else:
        triggers.append(
            {"metric": "profit_pct_gte", "operator": ">=", "value": max(15, round(profit_pct + 5, 1)), "enabled": True}
        )
        triggers.append(
            {"metric": "profit_pct_lte", "operator": "<=", "value": min(-10, round(profit_pct - 5, 1)), "enabled": True}
        )
    return triggers


def infer_plan_type(decision_label, question=""):
    text = str(decision_label or "") + " " + str(question or "")
    if any(word in text for word in ["止盈", "卖", "减仓", "清仓", "控仓"]):
        return "take_profit"
    if any(word in text for word in ["定投"]):
        return "dca"
    if any(word in text for word in ["买", "加仓", "补仓", "建仓", "试仓"]):
        return "buy"
    return "hold"


def evaluate_decision_plans(plans, portfolio_value):
    portfolio_value = portfolio_value or {}
    holdings = portfolio_value.get("holdings", []) or []
    total_value = _to_float(portfolio_value.get("total_value"))
    holding_by_code = {str(h.get("code", "")).strip(): h for h in holdings}
    alerts = []
    today = datetime.now().strftime("%Y-%m-%d")

    for plan in plans or []:
        if plan.get("status", "active") != "active":
            continue
        if _is_snoozed(plan, today):
            continue
        code = str(plan.get("fund_code", "")).strip()
        holding = holding_by_code.get(code)
        if not holding:
            continue
        if str(plan.get("last_triggered_at", "")).startswith(today):
            continue

        profit_pct = _to_float(holding.get("profit_pct"))
        amount = _to_float(holding.get("amount"))
        weight_pct = amount / total_value * 100 if total_value > 0 else _to_float(holding.get("portfolio_weight_pct"))
        tracking = plan.setdefault("tracking", {})
        peak_profit_pct = max(_to_float(tracking.get("peak_profit_pct")), profit_pct)
        tracking["peak_profit_pct"] = round(peak_profit_pct, 2)
        drawdown_pct = max(0, peak_profit_pct - profit_pct)

        matching_signatures = []
        # 已处理签名集合：兼容旧的单值 processed_trigger_signature 字段。
        processed_set = _processed_signatures(plan)
        for trigger in plan.get("triggers", []) or []:
            if not trigger.get("enabled", True):
                continue
            metric = trigger.get("metric")
            value = {
                "profit_pct_gte": profit_pct,
                "profit_pct_lte": profit_pct,
                "profit_drawdown_gte": drawdown_pct,
                "position_weight_gte": weight_pct,
            }.get(metric)
            if value is None:
                continue
            is_triggered = _compare(value, trigger.get("operator", ">="), _to_float(trigger.get("value")))
            signature = _trigger_signature(trigger)
            if is_triggered:
                matching_signatures.append(signature)
            # 仅当该签名未被处理过时才报警，避免幽灵提醒重复触发。
            if is_triggered and signature not in processed_set:
                alerts.append(_build_plan_alert(plan, holding, trigger, value, peak_profit_pct))
                break
        # 清除已不再匹配的旧签名，使条件再次满足时可重新提醒。
        new_processed = [s for s in processed_set if s in matching_signatures]
        _set_processed_signatures(plan, new_processed)
    return alerts


def build_review_workbench(plans, portfolio_value):
    """Build a read-only review dashboard for AI decision plans."""
    portfolio_value = portfolio_value or {}
    holdings = portfolio_value.get("holdings", []) or []
    total_value = _to_float(portfolio_value.get("total_value"))
    holding_by_code = {str(h.get("code", "")).strip(): h for h in holdings}
    items = []
    today = datetime.now().strftime("%Y-%m-%d")
    summary = {
        "active": 0,
        "triggered": 0,
        "watching": 0,
        "handled": 0,
        "snoozed": 0,
        "missing_holding": 0,
        "paused": 0,
        "completed": 0,
    }

    for plan in plans or []:
        status = plan.get("status", "active")
        snoozed = _is_snoozed(plan, today)
        if plan.get("last_handled_at"):
            summary["handled"] += 1
        if snoozed:
            summary["snoozed"] += 1
        if status == "paused":
            summary["paused"] += 1
        elif status == "completed":
            summary["completed"] += 1
        elif status == "active":
            summary["active"] += 1

        code = str(plan.get("fund_code", "")).strip()
        holding = holding_by_code.get(code)
        if status != "active":
            items.append(_build_review_item(plan, None, status, "已暂停" if status == "paused" else "已完成", "normal"))
            continue
        if snoozed:
            summary["watching"] += 1
            items.append(
                _build_review_item(plan, holding, status, "已延后至 " + str(plan.get("snoozed_until", "")), "normal")
            )
            continue
        if not holding:
            summary["missing_holding"] += 1
            items.append(_build_review_item(plan, None, status, "未在当前持仓中", "medium"))
            continue

        profit_pct = _to_float(holding.get("profit_pct"))
        amount = _to_float(holding.get("amount"))
        weight_pct = amount / total_value * 100 if total_value > 0 else _to_float(holding.get("portfolio_weight_pct"))
        peak_profit_pct = max(_to_float((plan.get("tracking") or {}).get("peak_profit_pct")), profit_pct)
        drawdown_pct = max(0, peak_profit_pct - profit_pct)
        metric_values = {
            "profit_pct_gte": profit_pct,
            "profit_pct_lte": profit_pct,
            "profit_drawdown_gte": drawdown_pct,
            "position_weight_gte": weight_pct,
        }

        processed_set = _processed_signatures(plan)
        triggered = []
        next_trigger = ""
        current_value = 0
        distance_text = ""
        for trigger in plan.get("triggers", []) or []:
            if not trigger.get("enabled", True):
                continue
            metric = trigger.get("metric")
            value = metric_values.get(metric)
            if value is None:
                continue
            threshold = _to_float(trigger.get("value"))
            if _compare(value, trigger.get("operator", ">="), threshold):
                triggered.append((trigger, value))
            if not next_trigger:
                next_trigger = describe_trigger(trigger)
                current_value = value
                distance_text = _describe_distance(trigger, value)

        if triggered:
            first, first_value = triggered[0]
            if _trigger_signature(first) in processed_set:
                summary["watching"] += 1
                state = "已处理，等待复盘条件解除"
                items.append(
                    _build_review_item(plan, holding, status, state, "normal", describe_trigger(first), first_value)
                )
            else:
                summary["triggered"] += 1
                state = "已触发复盘：" + TRIGGER_LABELS.get(first.get("metric"), "复盘条件")
                items.append(
                    _build_review_item(plan, holding, status, state, "high", describe_trigger(first), first_value)
                )
        else:
            summary["watching"] += 1
            state = "继续观察"
            if distance_text:
                state += "，" + distance_text
            items.append(_build_review_item(plan, holding, status, state, "normal", next_trigger, current_value))

    priority_rank = {"high": 0, "medium": 1, "normal": 2}
    items.sort(key=lambda item: (priority_rank.get(item.get("priority"), 3), item.get("fund_code", "")))
    summary["total"] = len(plans or [])
    return {"summary": summary, "items": items}


def _build_plan_alert(plan, holding, trigger, value, peak_profit_pct):
    code = str(plan.get("fund_code", ""))
    name = str(plan.get("fund_name") or holding.get("name") or ("基金" + code))
    metric = trigger.get("metric")
    label = TRIGGER_LABELS.get(metric, "复盘条件")
    target = _to_float(trigger.get("value"))
    message = (
        name
        + " 的 "
        + PLAN_TYPE_LABELS.get(plan.get("plan_type"), "AI计划")
        + " 已触发："
        + label
        + " "
        + _fmt_pct(value)
        + "，复盘线 "
        + _fmt_pct(target)
        + "。"
    )
    return {
        "fund_code": code,
        "fund_name": name,
        "alert_type": "AI计划复盘",
        "message": message,
        "priority": "high",
        "details": {
            "plan_id": plan.get("id"),
            "plan_type": plan.get("plan_type"),
            "metric": metric,
            "value": round(value, 2),
            "threshold": round(target, 2),
            "peak_profit_pct": round(peak_profit_pct, 2),
        },
    }


def _build_review_item(plan, holding, status, state, priority, next_trigger="", current_value=0):
    code = str(plan.get("fund_code", ""))
    holding = holding or {}
    return {
        "plan_id": plan.get("id", ""),
        "fund_code": code,
        "fund_name": str(plan.get("fund_name") or holding.get("name") or ("基金" + code)),
        "plan_type": plan.get("plan_type", ""),
        "plan_type_label": PLAN_TYPE_LABELS.get(plan.get("plan_type"), "AI计划"),
        "decision_label": plan.get("decision_label", ""),
        "status": status,
        "state": state,
        "priority": priority,
        "next_trigger": next_trigger,
        "current_value": round(_to_float(current_value), 2),
        "summary": plan.get("summary", ""),
        "created_at": plan.get("created_at", ""),
        "last_triggered_at": plan.get("last_triggered_at", ""),
        "last_handled_at": plan.get("last_handled_at", ""),
        "last_handled_action": plan.get("last_handled_action", ""),
        "last_handled_note": plan.get("last_handled_note", ""),
        "snoozed_until": plan.get("snoozed_until", ""),
        "handling_state": describe_handling_state(plan),
        "handled_count": len(plan.get("handled_records", []) or []),
    }


def describe_handling_state(plan):
    if _is_snoozed(plan):
        return "已延后至 " + str(plan.get("snoozed_until", ""))
    action = str(plan.get("last_handled_action", ""))
    if action == "processed":
        return "已处理：" + str(plan.get("last_handled_at", ""))
    if action == "snoozed":
        return "已延后：" + str(plan.get("last_handled_at", ""))
    if action == "adjusted_trigger":
        return "已调整复盘线：" + str(plan.get("last_handled_at", ""))
    return "未处理"


def describe_trigger(trigger):
    metric = trigger.get("metric")
    label = TRIGGER_LABELS.get(metric, metric)
    return label + " " + _fmt_pct(trigger.get("value"))


def _first_matching_trigger(plan, portfolio_value):
    portfolio_value = portfolio_value or {}
    holding = _find_holding(plan, portfolio_value)
    if not holding:
        return None
    values = _metric_values(plan, holding, portfolio_value)
    for trigger in plan.get("triggers", []) or []:
        if not trigger.get("enabled", True):
            continue
        value = values.get(trigger.get("metric"))
        if value is not None and _compare(value, trigger.get("operator", ">="), _to_float(trigger.get("value"))):
            return trigger
    return None


def _all_matching_signatures(plan, portfolio_value):
    """返回当前所有命中触发器的签名列表，用于一次处理覆盖全部命中条件。"""
    portfolio_value = portfolio_value or {}
    holding = _find_holding(plan, portfolio_value)
    if not holding:
        return []
    values = _metric_values(plan, holding, portfolio_value)
    signatures = []
    for trigger in plan.get("triggers", []) or []:
        if not trigger.get("enabled", True):
            continue
        value = values.get(trigger.get("metric"))
        if value is not None and _compare(value, trigger.get("operator", ">="), _to_float(trigger.get("value"))):
            signatures.append(_trigger_signature(trigger))
    return signatures


def _processed_signatures(plan):
    """已处理签名集合；兼容旧的单值 processed_trigger_signature 字段。"""
    sigs = list(plan.get("processed_signatures") or [])
    legacy = str(plan.get("processed_trigger_signature") or "")
    if legacy and legacy not in sigs:
        sigs.append(legacy)
    return sigs


def _set_processed_signatures(plan, signatures):
    plan["processed_signatures"] = list(signatures or [])
    # 同步旧字段为首个签名，保持向后兼容展示。
    plan["processed_trigger_signature"] = plan["processed_signatures"][0] if plan["processed_signatures"] else ""


def _find_holding(plan, portfolio_value):
    code = str(plan.get("fund_code", "")).strip()
    for holding in (portfolio_value or {}).get("holdings", []) or []:
        if str(holding.get("code", "")).strip() == code:
            return holding
    return None


def _metric_values(plan, holding, portfolio_value):
    total_value = _to_float((portfolio_value or {}).get("total_value"))
    profit_pct = _to_float((holding or {}).get("profit_pct"))
    amount = _to_float((holding or {}).get("amount"))
    weight_pct = (
        amount / total_value * 100 if total_value > 0 else _to_float((holding or {}).get("portfolio_weight_pct"))
    )
    peak_profit_pct = max(_to_float((plan.get("tracking") or {}).get("peak_profit_pct")), profit_pct)
    drawdown_pct = max(0, peak_profit_pct - profit_pct)
    return {
        "profit_pct_gte": profit_pct,
        "profit_pct_lte": profit_pct,
        "profit_drawdown_gte": drawdown_pct,
        "position_weight_gte": weight_pct,
    }


def _build_handling_record(plan, action, note="", portfolio_value=None, trigger=None):
    holding = _find_holding(plan, portfolio_value or {})
    values = _metric_values(plan, holding or {}, portfolio_value or {}) if holding else {}
    metric = (trigger or {}).get("metric", "")
    return {
        "handled_at": _now(),
        "action": action,
        "note": str(note or "").strip(),
        "trigger": describe_trigger(trigger) if trigger else "",
        "trigger_signature": _trigger_signature(trigger) if trigger else "",
        "snapshot": {
            "profit_pct": round(_to_float(values.get("profit_pct_gte")), 2),
            "profit_drawdown_pct": round(_to_float(values.get("profit_drawdown_gte")), 2),
            "portfolio_weight_pct": round(_to_float(values.get("position_weight_gte")), 2),
            "amount": round(_to_float((holding or {}).get("amount")), 2),
            "metric": metric,
            "metric_value": round(_to_float(values.get(metric)), 2) if metric else 0,
        },
    }


def _trigger_signature(trigger):
    if not trigger:
        return ""
    return "|".join(
        [
            str(trigger.get("metric", "")),
            str(trigger.get("operator", ">=")),
            str(round(_to_float(trigger.get("value")), 4)),
        ]
    )


def _is_snoozed(plan, today=None):
    snoozed_until = str(plan.get("snoozed_until", "") or "")
    if not snoozed_until:
        return False
    today = today or datetime.now().strftime("%Y-%m-%d")
    return today < snoozed_until


def _describe_distance(trigger, value):
    metric = trigger.get("metric")
    target = _to_float(trigger.get("value"))
    value = _to_float(value)
    label = TRIGGER_LABELS.get(metric, "复盘线")
    if trigger.get("operator") == "<=":
        gap = value - target
        if gap > 0:
            return label + "还差 " + _fmt_pct(gap)
    else:
        gap = target - value
        if gap > 0:
            return label + "还差 " + _fmt_pct(gap)
    return label + "已接近"


def _compare(value, operator, threshold):
    if operator == "<=":
        return value <= threshold
    return value >= threshold


def _list_of_strings(value):
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _to_float(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _fmt_pct(value):
    return f"{_to_float(value):.1f}%"


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
