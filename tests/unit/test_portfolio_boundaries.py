"""持仓 repository 与行情 provider 边界测试。"""

import math
import time

import pandas as pd
import pytest

from yaoniu_fund.application.portfolio_manager import (
    PortfolioManager,
    validate_pending_orders,
    validate_portfolio_data,
)
from yaoniu_fund.infrastructure.storage.json_store import DataFileError, load_json_file
from yaoniu_fund.infrastructure.storage.portfolio_repository import PortfolioRepository


class FakeFundMarketProvider:
    """提供确定性净值和名称，确保单测不访问网络。"""

    def __init__(self):
        self.nav_calls = []
        self.name_calls = 0

    def fetch_nav_history(self, code):
        self.nav_calls.append(code)
        return pd.DataFrame({
            "净值日期": ["2026-07-10", "2026-07-11"],
            "单位净值": [1.0, 1.1],
        })

    def fetch_fund_names(self):
        self.name_calls += 1
        return pd.DataFrame({
            "基金代码": ["000001"],
            "基金简称": ["边界测试基金"],
        })


def build_repository(tmp_path):
    """构造带真实校验器的独立临时 repository。"""
    return PortfolioRepository(
        tmp_path / "portfolio.json",
        tmp_path / "pending.json",
        portfolio_validator=validate_portfolio_data,
        pending_validator=validate_pending_orders,
    )


def test_repository_rejects_invalid_money_without_overwriting_valid_ledger(tmp_path):
    """repository 收到 NaN 成本时必须拒绝写入，并保留原持仓账本。"""
    # Arrange
    repository = build_repository(tmp_path)
    valid = [{
        "code": "000001",
        "name": "测试基金",
        "cost": 100,
        "shares": 100,
        "entry_nav": 1,
    }]
    repository.save_portfolio(valid)

    # Act / Assert
    with pytest.raises(DataFileError, match="成本无效"):
        repository.save_portfolio([{
            "code": "000001",
            "name": "测试基金",
            "cost": math.nan,
            "shares": 100,
            "entry_nav": 1,
        }])

    assert load_json_file(repository.config_file, [], strict=True) == valid


def test_repository_rejects_unknown_status_without_overwriting_valid_ledger(tmp_path):
    """repository 收到未知持仓状态时必须拒绝写入，并保留原持仓账本。"""
    # Arrange
    repository = build_repository(tmp_path)
    valid = [{
        "code": "000001",
        "name": "测试基金",
        "cost": 100,
        "shares": 100,
        "entry_nav": 1,
        "status": "open",
    }]
    repository.save_portfolio(valid)

    # Act / Assert
    with pytest.raises(DataFileError, match="持仓状态无效"):
        repository.save_portfolio([{**valid[0], "status": "unknown"}])

    assert load_json_file(repository.config_file, [], strict=True) == valid


def test_repository_rejects_malformed_execution_record_without_overwriting_ledger(tmp_path):
    """执行流水包含非对象元素时必须拒绝写入，不能留下部分损坏账本。"""
    # Arrange
    repository = build_repository(tmp_path)
    valid = [{
        "code": "000001",
        "name": "测试基金",
        "cost": 100,
        "shares": 100,
        "entry_nav": 1,
        "execution_records": [],
    }]
    repository.save_portfolio(valid)

    # Act / Assert
    with pytest.raises(DataFileError, match="执行流水结构无效"):
        repository.save_portfolio([{**valid[0], "execution_records": ["broken"]}])

    assert load_json_file(repository.config_file, [], strict=True) == valid


def test_injected_repositories_keep_independent_canonical_state(tmp_path):
    """不同 repository 的 manager 必须隔离活跃状态，不能互相串持仓。"""
    # Arrange
    first_repository = PortfolioRepository(
        tmp_path / "first" / "portfolio.json",
        tmp_path / "first" / "pending.json",
        portfolio_validator=validate_portfolio_data,
        pending_validator=validate_pending_orders,
    )
    second_repository = PortfolioRepository(
        tmp_path / "second" / "portfolio.json",
        tmp_path / "second" / "pending.json",
        portfolio_validator=validate_portfolio_data,
        pending_validator=validate_pending_orders,
    )
    first_repository.save_portfolio([{
        "code": "000001", "name": "第一只", "cost": 100, "shares": 100,
    }])
    second_repository.save_portfolio([{
        "code": "000002", "name": "第二只", "cost": 200, "shares": 100,
    }])

    # Act
    first = PortfolioManager(repository=first_repository, market_provider=FakeFundMarketProvider())
    second = PortfolioManager(repository=second_repository, market_provider=FakeFundMarketProvider())

    # Assert
    assert first.get_holding("000001")["name"] == "第一只"
    assert first.get_holding("000002") is None
    assert second.get_holding("000002")["name"] == "第二只"
    assert second.get_holding("000001") is None


def test_injected_market_provider_is_cached_and_never_needs_akshare(tmp_path):
    """注入行情 provider 后，净值与名称应精确解析并由应用层缓存。"""
    # Arrange
    repository = build_repository(tmp_path)
    provider = FakeFundMarketProvider()
    manager = PortfolioManager(repository=repository, market_provider=provider)

    # Act
    snapshot = manager.get_nav_snapshot("000001")
    current_nav = manager.get_current_nav("000001")
    first_name = manager.get_fund_name("000001")
    second_name = manager.get_fund_name("000001")

    # Assert
    assert snapshot == {
        "current_nav": 1.1,
        "previous_nav": 1.0,
        "nav_date": "2026-07-11",
        "previous_nav_date": "2026-07-10",
        "daily_nav_change_pct": 10.0,
        "has_daily_change": True,
    }
    assert current_nav == 1.1
    assert provider.nav_calls == ["000001"]
    assert first_name == second_name == "边界测试基金"
    assert provider.name_calls == 1


def test_explicit_nav_refresh_invalidates_value_and_snapshot_caches(tmp_path):
    """手动或定时刷新后，净值快照必须重新访问 provider 并返回新数据。"""
    class MutableProvider(FakeFundMarketProvider):
        def __init__(self):
            super().__init__()
            self.current_nav = 1.1

        def fetch_nav_history(self, code):
            self.nav_calls.append(code)
            return pd.DataFrame({
                "净值日期": ["2026-07-10", "2026-07-11"],
                "单位净值": [1.0, self.current_nav],
            })

    # Arrange
    provider = MutableProvider()
    manager = PortfolioManager(repository=build_repository(tmp_path), market_provider=provider)
    first = manager.get_nav_snapshot("000001")
    provider.current_nav = 2.0

    # Act
    manager.clear_nav_cache()
    refreshed = manager.get_nav_snapshot("000001")

    # Assert
    assert first["current_nav"] == 1.1
    assert refreshed["current_nav"] == 2.0
    assert refreshed["daily_nav_change_pct"] == 100.0
    assert provider.nav_calls == ["000001", "000001"]


def test_portfolio_allocation_excludes_closed_and_zero_share_holdings(tmp_path):
    """资产配置只能统计开放且有份额的持仓，不能把清仓审计行算回组合。"""
    # Arrange
    provider = FakeFundMarketProvider()
    manager = PortfolioManager(repository=build_repository(tmp_path), market_provider=provider)
    manager.portfolio = [
        {
            "code": "CLOSED",
            "name": "科技已清仓",
            "cost": 100,
            "shares": 100,
            "entry_nav": 1,
            "status": "closed",
        },
        {
            "code": "ZERO",
            "name": "消费零份额",
            "cost": 0,
            "shares": 0,
            "entry_nav": 1,
            "status": "open",
        },
        {
            "code": "OPEN",
            "name": "债券持仓",
            "cost": 100,
            "shares": 100,
            "entry_nav": 1,
            "status": "open",
        },
    ]

    # Act
    allocation = manager.get_portfolio_allocation()

    # Assert
    assert allocation == {"债券": 100.0}
    assert provider.nav_calls == ["OPEN"]


def test_market_provider_failure_retries_three_times_then_caches_zero_snapshot(tmp_path, monkeypatch):
    """行情 provider 连续失败时应只重试三次，并缓存明确的零值降级结果。"""
    class FailingProvider:
        def __init__(self):
            self.nav_calls = 0

        def fetch_nav_history(self, _code):
            self.nav_calls += 1
            raise TimeoutError("simulated market timeout")

        def fetch_fund_names(self):
            raise AssertionError("本用例不应读取基金名称")

    # Arrange
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    provider = FailingProvider()
    manager = PortfolioManager(repository=build_repository(tmp_path), market_provider=provider)

    # Act
    first = manager.get_nav_snapshot("000009")
    second = manager.get_nav_snapshot("000009")

    # Assert
    assert first == second == {
        "current_nav": 0,
        "previous_nav": 0,
        "nav_date": "",
        "previous_nav_date": "",
        "daily_nav_change_pct": 0,
        "has_daily_change": False,
    }
    assert provider.nav_calls == 3
