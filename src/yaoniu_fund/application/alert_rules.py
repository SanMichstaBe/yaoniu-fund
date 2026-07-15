"""
User-configurable alert rules.
"""

import uuid
from datetime import datetime

from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

METRIC_OPTIONS = {
    "market_score": "市场情绪分",
    "price_percentile": "价格分位",
    "holding_loss_pct": "持仓亏损比例",
    "single_position_pct": "单只持仓占比",
}


class AlertRuleManager:
    def __init__(self, path="alert_rules.json"):
        self.path = path
        self.data = self._load()

    def _load(self):
        data = load_json_file(self.path, {"rules": []})
        if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
            return {"rules": []}
        return data

    def _save(self):
        save_json_file(self.path, self.data)

    def list_rules(self):
        return list(self.data.get("rules", []))

    def add_rule(self, name, metric, operator, threshold, enabled=True):
        rule = {
            "id": datetime.now().strftime("%Y%m%d%H%M%S%f") + "-" + uuid.uuid4().hex[:8],
            "name": str(name or "").strip() or METRIC_OPTIONS.get(metric, "自定义提醒"),
            "metric": metric,
            "operator": operator,
            "threshold": float(threshold),
            "enabled": bool(enabled),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.data.setdefault("rules", []).append(rule)
        self._save()
        return rule

    def delete_rule(self, rule_id):
        before = len(self.data.get("rules", []))
        self.data["rules"] = [rule for rule in self.data.get("rules", []) if rule.get("id") != rule_id]
        deleted = len(self.data["rules"]) != before
        if deleted:
            self._save()
        return deleted

    def set_enabled(self, rule_id, enabled):
        for rule in self.data.get("rules", []):
            if rule.get("id") == rule_id:
                rule["enabled"] = bool(enabled)
                self._save()
                return True
        return False


def evaluate_alert_rules(rules, sentiment, valuation, portfolio_value):
    """Return alert payloads for enabled rules that are currently triggered."""
    alerts = []
    sentiment = sentiment or {}
    valuation = valuation or {}
    portfolio_value = portfolio_value or {}
    holdings = portfolio_value.get("holdings", []) or []
    total_value = float(portfolio_value.get("total_value", 0) or 0)

    for rule in rules or []:
        if not rule.get("enabled", True):
            continue
        metric = rule.get("metric")
        threshold = float(rule.get("threshold", 0) or 0)
        operator = rule.get("operator", "<=")

        if metric == "market_score":
            value = float(sentiment.get("score", 0) or 0)
            if _compare(value, operator, threshold):
                alerts.append(_market_alert(rule, "MARKET", "市场", value))
        elif metric == "price_percentile":
            value = float(valuation.get("pe_percentile", 0) or 0)
            if _compare(value, operator, threshold):
                alerts.append(_market_alert(rule, "MARKET", "市场", value))
        elif metric == "holding_loss_pct":
            for holding in holdings:
                loss_pct = abs(min(0, float(holding.get("profit_pct", 0) or 0)))
                if _compare(loss_pct, operator, threshold):
                    alerts.append(_holding_alert(rule, holding, loss_pct, "亏损比例"))
        elif metric == "single_position_pct" and total_value > 0:
            for holding in holdings:
                pct = float(holding.get("amount", 0) or 0) / total_value * 100
                if _compare(pct, operator, threshold):
                    alerts.append(_holding_alert(rule, holding, pct, "单只占比"))

    return alerts


def _compare(value, operator, threshold):
    if operator == ">=":
        return value >= threshold
    if operator == "<=":
        return value <= threshold
    if operator == ">":
        return value > threshold
    if operator == "<":
        return value < threshold
    if operator in ("==", "="):
        return value == threshold
    return value <= threshold


def _market_alert(rule, code, name, value):
    label = METRIC_OPTIONS.get(rule.get("metric"), "指标")
    return {
        "fund_code": code,
        "fund_name": name,
        "alert_type": "自定义提醒",
        "message": rule.get("name", label)
        + "：当前"
        + label
        + "为 "
        + _fmt(value)
        + "，触发阈值 "
        + _fmt(rule.get("threshold", 0)),
        "priority": "high",
        "details": {"rule_id": rule.get("id"), "metric": rule.get("metric"), "value": value},
    }


def _holding_alert(rule, holding, value, label):
    code = str(holding.get("code", ""))
    name = str(holding.get("name", "基金" + code))
    return {
        "fund_code": code,
        "fund_name": name,
        "alert_type": "自定义提醒",
        "message": rule.get("name", label)
        + "："
        + name
        + " 当前"
        + label
        + "为 "
        + _fmt(value)
        + "%，触发阈值 "
        + _fmt(rule.get("threshold", 0))
        + "%",
        "priority": "high",
        "details": {"rule_id": rule.get("id"), "metric": rule.get("metric"), "value": value},
    }


def _fmt(value):
    try:
        return f"{float(value):.1f}"
    except (TypeError, ValueError):
        return str(value)
