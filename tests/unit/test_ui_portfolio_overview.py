"""我的组合只读总览测试。"""

from datetime import datetime

from yaoniu_fund.ui.pages import portfolio_overview


class FakeContainer:
    """Minimal Streamlit context manager used by external UI mocks."""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False


def test_summary_html_uses_china_market_profit_colors():
    """总收益为正且日收益为负时，应分别使用红涨和绿跌样式。"""
    # Arrange
    portfolio_value = {
        "holdings": [{"code": "000001"}],
        "total_cost": 10000.0,
        "total_value": 11200.0,
        "total_profit": 1200.0,
        "total_profit_pct": 12.0,
        "daily_profit": -80.0,
        "daily_profit_pct": -0.71,
    }

    # Act
    html = portfolio_overview.build_portfolio_summary_html(portfolio_value)

    # Assert
    assert 'portfolio-summary-value positive">+1,200 元' in html
    assert 'portfolio-summary-value negative">-80 元' in html
    assert "最近净值日 -0.71%" in html
    assert "持仓数量" in html and "1 只" in html


def test_holdings_table_escapes_name_and_marks_uncovered_holding():
    """AI 未覆盖持仓时，应显示待判断且转义基金名称。"""
    # Arrange
    holdings = [
        {
            "code": "000001",
            "name": "<script>测试基金</script>",
            "amount": 1000.0,
            "profit": 20.0,
            "profit_pct": 2.0,
            "daily_profit": -5.0,
            "daily_profit_pct": -0.5,
        }
    ]

    # Act
    html = portfolio_overview.build_holdings_table_html(holdings, {"status": "ok", "tags": {}})

    # Assert
    assert "<script>" not in html
    assert "&lt;script&gt;测试基金&lt;/script&gt;" in html
    assert "待 AI 判断" in html
    assert 'class="positive"' in html
    assert 'class="negative"' in html


def test_holdings_table_disabled_ai_never_fills_local_recommendation():
    """远程 AI 未启用时，结论列只能显示 AI 未启用。"""
    # Arrange
    holdings = [
        {
            "code": "000001",
            "name": "测试基金",
            "amount": 1000.0,
            "profit": 0.0,
            "profit_pct": 0.0,
        }
    ]

    # Act
    html = portfolio_overview.build_holdings_table_html(holdings, {"status": "disabled", "tags": {}})

    # Assert
    assert "AI未启用" in html
    assert "强势持有" not in html
    assert "建议买入" not in html


def test_previous_snapshot_excludes_today_overwrite():
    """选择对比快照时，应取今天之前最后一条而不是今天覆盖记录。"""
    # Arrange
    snapshots = [
        {"date": "2026-07-11", "total_value": 9000},
        {"date": "2026-07-12", "total_value": 9500},
        {"date": "2026-07-13", "total_value": 10000},
    ]

    # Act
    previous = portfolio_overview.select_previous_snapshot(snapshots, datetime(2026, 7, 13, 12, 0))

    # Assert
    assert previous == {"date": "2026-07-12", "total_value": 9500}


def test_render_overview_uses_injected_read_only_dependencies(monkeypatch):
    """总览渲染应读取快照并请求 AI 标签，但不需要任何资金写入 handler。"""
    # Arrange
    markdown_calls = []
    info_calls = []
    caption_calls = []
    dependency_calls = []
    portfolio_value = {
        "holdings": [
            {
                "code": "000001",
                "name": "测试基金",
                "amount": 1000.0,
                "profit": 10.0,
                "profit_pct": 1.0,
            }
        ],
        "total_cost": 990.0,
        "total_value": 1000.0,
        "total_profit": 10.0,
        "total_profit_pct": 1.0,
    }
    monkeypatch.setattr(
        portfolio_overview.st,
        "markdown",
        lambda body, **kwargs: markdown_calls.append((body, kwargs)),
    )
    monkeypatch.setattr(portfolio_overview.st, "info", lambda body, **kwargs: info_calls.append((body, kwargs)))
    monkeypatch.setattr(
        portfolio_overview.st,
        "caption",
        lambda body, **kwargs: caption_calls.append((body, kwargs)),
    )
    monkeypatch.setattr(portfolio_overview.st, "warning", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(portfolio_overview.st, "button", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(portfolio_overview.st, "columns", lambda _spec: [FakeContainer(), FakeContainer()])
    monkeypatch.setattr(portfolio_overview.st, "spinner", lambda *_args, **_kwargs: FakeContainer())
    monkeypatch.setattr(portfolio_overview.st, "expander", lambda *_args, **_kwargs: FakeContainer())

    def snapshot_loader():
        dependency_calls.append("snapshot_loader")
        return []

    def snapshot_diff_builder(holdings, previous):
        dependency_calls.append(("snapshot_diff", holdings, previous))
        return {"has_diff": False}

    def holding_advisor(holdings, value):
        dependency_calls.append(("holding_advisor", holdings, value))

    def tag_loader(value, force_refresh=False):
        dependency_calls.append(("tag_loader", value, force_refresh))
        return {"status": "disabled", "tags": {}}

    # Act
    portfolio_overview.render_portfolio_overview(
        portfolio_value,
        holding_advisor=holding_advisor,
        tag_loader=tag_loader,
        snapshot_loader=snapshot_loader,
        snapshot_diff_builder=snapshot_diff_builder,
        now=datetime(2026, 7, 13, 12, 0),
    )

    # Assert
    holdings = portfolio_value["holdings"]
    assert dependency_calls == [
        ("tag_loader", portfolio_value, True),
        ("holding_advisor", holdings, portfolio_value),
        "snapshot_loader",
        ("snapshot_diff", holdings, None),
    ]
    assert any("PORTFOLIO SNAPSHOT" in body for body, _kwargs in markdown_calls)
    assert any("HOLDING DECISION" in body for body, _kwargs in markdown_calls)
    assert any("尚无历史组合快照" in body for body, _kwargs in caption_calls)
    assert any("以 AI 结论为准" in body for body, _kwargs in info_calls)
