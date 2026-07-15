"""
Position-discipline risk-budget domain rules.

Lets the user set custom exposure limits across three dimensions — single fund,
asset category and industry theme — and reports breaches. Read-only over the
portfolio; it only stores the user's limits. Out of the box only a 25%
single-fund cap is active, so behaviour matches the previous fixed rule until
the user opts into category / theme limits.
"""

from yaoniu_fund.domain.portfolio_rebalancer import classify_fund
from yaoniu_fund.domain.portfolio_risk_manager import PortfolioRiskManager
from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

DEFAULT_SINGLE_CAP = 25.0

DIMENSION_LABELS = {
    "single": "单只基金",
    "category": "资产大类",
    "theme": "行业主题",
}


class RiskBudgetManager:
    def __init__(self, path="risk_budget.json"):
        self.path = path
        self.data = self._load()

    def _load(self):
        data = load_json_file(self.path, {})
        return data if isinstance(data, dict) else {}

    def _save(self):
        save_json_file(self.path, self.data)

    def single_fund_cap(self):
        return _to_float(self.data.get("single_fund_cap"), DEFAULT_SINGLE_CAP)

    def fund_caps(self):
        caps = self.data.get("fund_caps")
        return caps if isinstance(caps, dict) else {}

    def category_caps(self):
        caps = self.data.get("category_caps")
        return {k: _to_float(v) for k, v in caps.items()} if isinstance(caps, dict) else {}

    def theme_caps(self):
        caps = self.data.get("theme_caps")
        return {k: _to_float(v) for k, v in caps.items()} if isinstance(caps, dict) else {}

    def save_config(self, *, single_fund_cap=None, category_caps=None, theme_caps=None, fund_caps=None):
        if single_fund_cap is not None:
            self.data["single_fund_cap"] = _to_float(single_fund_cap, DEFAULT_SINGLE_CAP)
        if category_caps is not None:
            # Drop blank / non-positive caps so "未设置" means no limit.
            self.data["category_caps"] = {k: _to_float(v) for k, v in category_caps.items() if _to_float(v) > 0}
        if theme_caps is not None:
            self.data["theme_caps"] = {k: _to_float(v) for k, v in theme_caps.items() if _to_float(v) > 0}
        if fund_caps is not None:
            self.data["fund_caps"] = {k: _to_float(v) for k, v in fund_caps.items() if _to_float(v) > 0}
        self._save()
        return self.data


def build_budget_check(holdings, total_value, manager=None):
    """Return budget breaches across single-fund / category / theme dimensions."""
    manager = manager or RiskBudgetManager()
    total_value = _to_float(total_value)
    holdings = holdings or []
    breaches = []
    if total_value <= 0 or not holdings:
        return breaches

    single_cap = manager.single_fund_cap()
    fund_caps = manager.fund_caps()
    for holding in holdings:
        code = str(holding.get("code", ""))
        weight = _to_float(holding.get("amount")) / total_value * 100
        cap = _to_float(fund_caps.get(code), single_cap) if fund_caps.get(code) else single_cap
        if weight > cap:
            breaches.append(_breach(
                "single", code, holding.get("name", "") or code, weight, cap, fund_code=code,
            ))

    breaches.extend(_aggregate_breaches(
        "category", holdings, total_value, classify_fund, manager.category_caps()))
    breaches.extend(_aggregate_breaches(
        "theme", holdings, total_value, PortfolioRiskManager._classify, manager.theme_caps()))

    breaches.sort(key=lambda b: b["over_pct"], reverse=True)
    return breaches


def _aggregate_breaches(dimension, holdings, total_value, classifier, caps):
    if not caps:
        return []
    grouped = {}
    for holding in holdings:
        group = classifier(holding.get("name", ""))
        grouped[group] = grouped.get(group, 0.0) + _to_float(holding.get("amount"))
    breaches = []
    for group, cap in caps.items():
        weight = grouped.get(group, 0.0) / total_value * 100
        if weight > cap:
            breaches.append(_breach(dimension, group, group, weight, cap))
    return breaches


def _breach(dimension, key, name, weight, cap, fund_code=""):
    return {
        "dimension": dimension,
        "dimension_label": DIMENSION_LABELS.get(dimension, dimension),
        "key": key,
        "name": name,
        "fund_code": fund_code,
        "current_pct": round(weight, 1),
        "limit_pct": round(cap, 1),
        "over_pct": round(weight - cap, 1),
    }


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)
