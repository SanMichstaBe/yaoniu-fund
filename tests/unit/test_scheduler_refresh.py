"""每日更新的缓存失效顺序测试。"""

from yaoniu_fund.application import alert_rules, decision_plan_manager, periodic_review, scheduler, valuation_tracker
from yaoniu_fund.infrastructure.providers import email_notifier


class FakePortfolioManager:
    """记录每日更新是否先清缓存再计算组合。"""

    def __init__(self):
        self.calls = []

    def clear_nav_cache(self):
        self.calls.append("clear_nav_cache")

    def calculate_portfolio_value(self):
        self.calls.append("calculate_portfolio_value")
        return {"holdings": [], "total_value": 0}


class FakeTechAnalyzer:
    """提供确定性的市场读数。"""

    def __init__(self):
        self._cache = {"old": 1}
        self._cache_time = {"old": 1}

    def get_market_sentiment(self):
        return {"score": 50, "level": "中性"}

    def get_valuation_percentile(self):
        return {"pe_percentile": 50, "level": "中性"}

    def update_sector_hotness(self):
        return None


class FakeEnhancedAnalyzer:
    """承载可清理的技术分析缓存。"""

    def __init__(self):
        self.tech_analyzer = FakeTechAnalyzer()


class FakeNotificationManager:
    """禁止单测写入真实通知账本。"""

    def add_alert(self, *_args, **_kwargs):
        return None

    def clear_old(self, _days):
        return None


def test_daily_update_clears_all_nav_caches_before_portfolio_calculation(monkeypatch):
    """每日更新必须先失效完整净值缓存，再计算市值与快照。"""
    # Arrange
    manager = FakePortfolioManager()
    analyzer = FakeEnhancedAnalyzer()
    monkeypatch.setattr(scheduler, "NotificationManager", FakeNotificationManager)
    monkeypatch.setattr(scheduler, "build_market_alert_payloads", lambda *_args: [])
    monkeypatch.setattr(periodic_review, "PortfolioSnapshotManager", lambda: type(
        "SnapshotManager",
        (),
        {"record": lambda self, _portfolio: None},
    )())
    monkeypatch.setattr(valuation_tracker, "ValuationTracker", lambda: type(
        "Tracker",
        (),
        {"record_market_valuation": lambda self, *_args: None},
    )())
    monkeypatch.setattr(alert_rules, "AlertRuleManager", lambda: type(
        "RuleManager",
        (),
        {"list_rules": lambda self: []},
    )())
    monkeypatch.setattr(alert_rules, "evaluate_alert_rules", lambda *_args: [])
    monkeypatch.setattr(decision_plan_manager, "DecisionPlanManager", lambda: type(
        "PlanManager",
        (),
        {"evaluate": lambda self, _portfolio: []},
    )())
    monkeypatch.setattr(email_notifier, "EmailNotifier", lambda: type(
        "Notifier",
        (),
        {"config": {"enabled": False}},
    )())

    # Act
    result = scheduler.daily_update(instances={"pm": manager, "ea": analyzer})

    # Assert
    assert result is True
    assert manager.calls == ["clear_nav_cache", "calculate_portfolio_value"]
    assert analyzer.tech_analyzer._cache == {}
    assert analyzer.tech_analyzer._cache_time == {}
