"""只读决策状态面板契约测试。"""

from yaoniu_fund.ui.components import status_panels


class FakeContext:
    """Minimal context manager used by mocked Streamlit containers."""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


def test_session_desk_escapes_clock_text_and_tolerates_dirty_sections(monkeypatch):
    """盘中面板必须转义时钟文案，并对脏分区安全降级。"""
    # Arrange
    markdown_calls = []
    captions = []
    writes = []
    monkeypatch.setattr(status_panels.st, "markdown", lambda body, **kwargs: markdown_calls.append((body, kwargs)))
    monkeypatch.setattr(status_panels.st, "caption", captions.append)
    monkeypatch.setattr(status_panels.st, "write", writes.append)
    monkeypatch.setattr(status_panels.st, "expander", lambda *args, **kwargs: FakeContext())
    session = {
        "clock": {
            "phase": "open",
            "label": "<b>盘中</b>",
            "tip": "A&B",
            "minutes_to_cutoff": 5,
            "can_target_today_nav": True,
        },
        "a_share": "broken",
        "us_market": [],
        "limitations": "单条限制",
        "related_set": {"reasons": "单条原因"},
    }

    # Act
    status_panels.render_session_desk(session)

    # Assert
    assert len(markdown_calls) == 1
    body, kwargs = markdown_calls[0]
    assert "&lt;b&gt;盘中&lt;/b&gt;" in body
    assert "A&amp;B" in body
    assert "距 15:00 约 5 分钟" in body
    assert kwargs == {"unsafe_allow_html": True}
    assert captions == ["盘中代理暂无数据，可点刷新重试。", "相关集：单条原因"]
    assert writes == ["- 单条限制"]


def test_change_percent_rejects_invalid_and_non_finite_values():
    """盘中涨跌幅遇到非法或非有限值时必须展示占位符。"""
    # Arrange
    values = (1.234, None, "broken", float("nan"), float("inf"))

    # Act
    formatted = [status_panels._format_change_pct(value) for value in values]

    # Assert
    assert formatted == ["+1.23%", "—", "—", "—", "—"]


def test_focus_summary_handles_missing_advisor_without_local_fallback(monkeypatch):
    """顾问数据缺失时应展示无动作与待刷新事实，不能生成本地建议。"""
    # Arrange
    markdown_calls = []
    captions = []
    errors = []
    warnings = []
    code_calls = []
    monkeypatch.setattr(status_panels.st, "markdown", lambda body, **kwargs: markdown_calls.append((body, kwargs)))
    monkeypatch.setattr(status_panels.st, "caption", captions.append)
    monkeypatch.setattr(status_panels.st, "error", errors.append)
    monkeypatch.setattr(status_panels.st, "warning", warnings.append)
    monkeypatch.setattr(status_panels.st, "code", lambda *args, **kwargs: code_calls.append((args, kwargs)))

    # Act
    status_panels.render_advisor_focus_summary("broken", {"label": "低可信", "score": float("nan")})

    # Assert
    assert len(markdown_calls) == 1
    assert "AI 今日没有要求处理的动作" in markdown_calls[0][0]
    assert "待录入持仓" in markdown_calls[0][0]
    assert "nan" not in markdown_calls[0][0].lower()
    assert captions == ["净值日期暂缺，决策时请降低仓位强度或先刷新。"]
    assert errors == []
    assert warnings == []
    assert code_calls == []


def test_data_transparency_rows_keep_scalar_warnings_as_whole_messages():
    """数据质量警告和缺口为字符串时必须按单条事实展示。"""
    # Arrange
    advisor = {"nav_freshness": "2026-07-13"}
    data_quality = {"label": "低可信", "warnings": "新闻超时", "missing": "财报"}
    context = {"valuation_heat": {"available": False, "message": "估值源不可用"}}

    # Act
    rows = status_panels.build_data_transparency_rows(advisor, data_quality, context)

    # Assert
    risk_row = next(row for row in rows if row["数据"] == "风险事实")
    missing_row = next(row for row in rows if row["数据"] == "数据缺口")
    valuation_row = next(row for row in rows if row["数据"] == "估值热度")
    assert risk_row == {"数据": "风险事实", "状态": "低可信", "说明": "新闻超时"}
    assert missing_row == {"数据": "数据缺口", "状态": "缺失", "说明": "财报"}
    assert valuation_row == {"数据": "估值热度", "状态": "降级", "说明": "估值源不可用"}


def test_execution_impact_summary_calculates_buy_weight_without_side_effects():
    """买入预览应精确计算静态仓位变化。"""
    # Arrange
    action = {"kind": "add", "value": 1000, "amount": 500}

    # Act
    summary = status_panels.build_execution_impact_summary(action, total_value=5000)

    # Assert
    assert summary == (
        "**执行前影响预览**：当前市值约 1,000 元，本次金额 500 元；"
        "买入后该基金约 1,500 元，占当前组合约 20.0% → 30.0%。"
    )


def test_execution_impact_summary_handles_reduction_and_invalid_amounts():
    """卖出预览应减少仓位，非有限金额则不生成伪预览。"""
    # Arrange
    action = {"kind": "sell", "value": 1000, "amount": 200}

    # Act
    reduction = status_panels.build_execution_impact_summary(action, total_value=5000)
    invalid = status_panels.build_execution_impact_summary(action, total_value=5000, executed_amount=float("nan"))

    # Assert
    assert reduction == (
        "**执行前影响预览**：当前市值约 1,000 元，本次金额 200 元；"
        "卖出后该基金约 800 元，占当前组合约 20.0% → 16.0%。"
    )
    assert invalid is None
