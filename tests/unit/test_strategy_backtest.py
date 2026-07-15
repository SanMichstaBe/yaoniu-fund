"""止盈策略回测日期边界测试。"""

from datetime import date, timedelta

import pandas as pd
import pytest

from yaoniu_fund.domain.strategy_backtest import run_take_profit_backtest


def _build_nav_frame(dates):
    return pd.DataFrame(
        {
            "净值日期": dates,
            "单位净值": [1.0 + index * 0.1 for index in range(len(dates))],
        }
    )


def test_default_end_date_uses_today_without_crashing():
    """未传结束日期时，应使用今天并完成回测。"""
    # Arrange
    today = date.today()
    dates = [today - timedelta(days=40), today - timedelta(days=20), today]
    nav_frame = _build_nav_frame(dates)

    # Act
    result = run_take_profit_backtest(
        "000001",
        100,
        dates[0].isoformat(),
        frequency="daily",
        nav_df=nav_frame,
    )

    # Assert
    assert result["ok"] is True
    assert result["invested"] == 300
    assert result["baseline_dca"]["final_value"] > 0


@pytest.mark.parametrize(
    ("start_date", "end_date"),
    [
        ("invalid", "2026-07-14"),
        ("2026-07-01", "invalid"),
        ("", "2026-07-14"),
        (pd.NaT, "2026-07-14"),
    ],
)
def test_invalid_dates_return_precise_error(start_date, end_date):
    """开始或结束日期非法时，应返回明确错误且不抛异常。"""
    # Arrange
    nav_frame = _build_nav_frame(pd.date_range("2026-07-01", periods=3, freq="D"))

    # Act
    result = run_take_profit_backtest(
        "000001",
        100,
        start_date,
        end_date,
        nav_df=nav_frame,
    )

    # Assert
    assert result == {"ok": False, "error": "回测日期无效"}


def test_reversed_date_range_returns_precise_error():
    """开始日期晚于结束日期时，应拒绝空回测区间。"""
    # Arrange
    nav_frame = _build_nav_frame(pd.date_range("2026-07-01", periods=3, freq="D"))

    # Act
    result = run_take_profit_backtest(
        "000001",
        100,
        "2026-07-14",
        "2026-07-01",
        nav_df=nav_frame,
    )

    # Assert
    assert result == {"ok": False, "error": "回测开始日期不能晚于结束日期"}


def test_date_range_without_nav_rows_returns_existing_error_contract():
    """合法日期区间没有可用净值时，应返回数据不足而不是异常。"""
    # Arrange
    nav_frame = _build_nav_frame(pd.date_range("2026-01-01", periods=3, freq="D"))

    # Act
    result = run_take_profit_backtest(
        "000001",
        100,
        "2026-07-01",
        "2026-07-14",
        nav_df=nav_frame,
    )

    # Assert
    assert result == {"ok": False, "error": "可用历史净值不足，无法模拟"}
