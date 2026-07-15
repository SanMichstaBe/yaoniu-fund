"""资金核心领域规则的边界契约测试。"""

import math

import pytest

from yaoniu_fund.domain.capital_allocator import (
    CAPITAL_MODE_NEW_MONEY,
    build_capital_allocation_plan,
)
from yaoniu_fund.domain.ledger_math import LedgerMathError, money, resolve_amount_nav_shares
from yaoniu_fund.domain.risk_budget import build_budget_check
from yaoniu_fund.domain.sell_discipline import build_sell_discipline


class StaticRiskManager:
    """为纯计算测试提供固定风险上限。"""

    def single_fund_cap(self):
        return 25.0

    def fund_caps(self):
        return {}

    def category_caps(self):
        return {}

    def theme_caps(self):
        return {}


class StaticSellConfig:
    """为纪律线测试提供固定阈值。"""

    def take_profit_pct(self):
        return 30.0

    def stop_loss_pct(self):
        return -15.0

    def drawdown_pp(self):
        return 10.0


@pytest.mark.parametrize("invalid_value", [math.nan, math.inf, -math.inf])
def test_non_finite_money_is_rejected(invalid_value):
    """金额为 NaN 或 Inf 时，必须抛出明确错误且不能进入后续账本计算。"""
    # Arrange / Act / Assert
    with pytest.raises(LedgerMathError) as error:
        money(invalid_value)

    assert error.value.error_code == "invalid_amount"


def test_trade_facts_mismatch_is_rejected_without_rounding_tolerance():
    """金额、净值和份额不一致时，必须拒绝成交事实而不是静默修正。"""
    # Arrange / Act / Assert
    with pytest.raises(LedgerMathError) as error:
        resolve_amount_nav_shares(amount=100, actual_nav=2, actual_shares=40)

    assert error.value.error_code == "amount_nav_shares_mismatch"
    assert error.value.message == "金额、净值、份额三者不一致，未写入"


def test_trade_facts_round_shares_to_four_decimal_places():
    """按成交净值计算份额时，应使用四位小数的统一精度。"""
    # Arrange
    amount = 100
    actual_nav = 1.2345

    # Act
    result = resolve_amount_nav_shares(amount=amount, actual_nav=actual_nav)

    # Assert
    assert result["amount"] == 100.0
    assert result["nav"] == 1.2345
    assert result["shares"] == 81.0045
    assert result["mode"] == "nav"


def test_risk_budget_triggers_only_above_the_exact_limit():
    """单只基金等于 25% 时不报警，超过至 25.1% 时才生成精确超限记录。"""
    # Arrange
    manager = StaticRiskManager()
    exact_limit = [{"code": "001", "name": "测试基金", "amount": 25_000}]
    over_limit = [{"code": "001", "name": "测试基金", "amount": 25_100}]

    # Act
    exact_breaches = build_budget_check(exact_limit, 100_000, manager)
    over_breaches = build_budget_check(over_limit, 100_000, manager)

    # Assert
    assert exact_breaches == []
    assert over_breaches == [{
        "dimension": "single",
        "dimension_label": "单只基金",
        "key": "001",
        "name": "测试基金",
        "fund_code": "001",
        "current_pct": 25.1,
        "limit_pct": 25.0,
        "over_pct": 0.1,
    }]


def test_sell_discipline_respects_exact_profit_and_loss_boundaries():
    """收益正好触及止盈或止损线时应触发，无峰值历史时不得误报回撤。"""
    # Arrange
    holdings = [
        {"code": "profit", "name": "止盈边界", "profit_pct": 30.0},
        {"code": "loss", "name": "止损边界", "profit_pct": -15.0},
        {"code": "plain", "name": "普通持仓", "profit_pct": 5.0},
    ]

    # Act
    results = {
        item["code"]: item
        for item in build_sell_discipline(holdings, snapshots=[], config=StaticSellConfig())
    }

    # Assert
    assert [signal["type"] for signal in results["profit"]["signals"]] == ["take_profit"]
    assert [signal["type"] for signal in results["loss"]["signals"]] == ["stop_loss"]
    assert "plain" not in results


def test_capital_allocation_clamps_negative_input_and_conserves_positive_money():
    """负数新增资金应归零；正数方案的计划金额与保留现金之和必须等于可配置金额。"""
    # Arrange
    manager = StaticRiskManager()

    # Act
    negative = build_capital_allocation_plan(
        [],
        current_total=0,
        input_amount=-1_000,
        capital_mode=CAPITAL_MODE_NEW_MONEY,
        risk_manager=manager,
    )
    positive = build_capital_allocation_plan(
        [],
        current_total=0,
        input_amount=10_000,
        capital_mode=CAPITAL_MODE_NEW_MONEY,
        risk_manager=manager,
    )

    # Assert
    assert negative["deployable_amount"] == 0.0
    assert negative["planned_amount"] == 0.0
    assert negative["reserve_amount"] == 0.0
    assert positive["deployable_amount"] == 10_000.0
    assert positive["planned_amount"] + positive["reserve_amount"] == positive["deployable_amount"]
