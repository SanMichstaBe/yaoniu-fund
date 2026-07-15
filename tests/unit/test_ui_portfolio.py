"""我的组合页面外壳测试。"""

import pytest

from yaoniu_fund.ui.components import layout
from yaoniu_fund.ui.pages import portfolio


def capture_portfolio_markup(monkeypatch):
    """Capture real page markup while faking only Streamlit output."""
    markdown_calls = []
    monkeypatch.setattr(layout.st, "markdown", lambda body, **kwargs: markdown_calls.append((body, kwargs)))
    return markdown_calls


def test_portfolio_with_holdings_shows_daily_content_before_low_frequency_maintenance(monkeypatch):
    """有持仓时，应先展示资产与 AI 内容，再把低频维护区放到页面末尾。"""
    # Arrange
    markdown_calls = capture_portfolio_markup(monkeypatch)
    calls = []
    portfolio_value = {"holdings": [{"code": "000001"}], "total_value": 1000.0}
    handlers = {
        "maintenance": lambda: calls.append("maintenance"),
        "load_context": lambda: calls.append("load_context") or portfolio_value,
        "empty_state": lambda: calls.append("empty_state"),
        "content": lambda value: calls.append(("content", value)),
    }

    # Act
    portfolio.render_portfolio_workspace(handlers, lambda module_id: module_id == "portfolio_guide")

    # Assert
    assert calls == ["load_context", ("content", portfolio_value), "maintenance"]
    assert any("看 AI 结论" in body for body, _kwargs in markdown_calls)
    assert any("持仓维护（低频）" in body for body, _kwargs in markdown_calls)
    assert any("上方已展示日常结论与资产信息" in body for body, _kwargs in markdown_calls)


def test_portfolio_without_holdings_keeps_data_entry_before_empty_state(monkeypatch):
    """空持仓时，应先提供数据录入，再渲染空状态且绝不调用组合内容。"""
    # Arrange
    capture_portfolio_markup(monkeypatch)
    calls = []
    handlers = {
        "maintenance": lambda: calls.append("maintenance"),
        "load_context": lambda: calls.append("load_context") or {"holdings": []},
        "empty_state": lambda: calls.append("empty_state"),
        "content": lambda _value: calls.append("content"),
    }

    # Act
    portfolio.render_portfolio_workspace(handlers, lambda _module_id: False)

    # Assert
    assert calls == ["load_context", "maintenance", "empty_state"]


def test_portfolio_guide_off_skips_workflow_but_keeps_data_entry_header(monkeypatch):
    """关闭组合引导时，只应隐藏流程条，数据录入标题仍必须存在。"""
    # Arrange
    markdown_calls = capture_portfolio_markup(monkeypatch)
    handlers = {
        "maintenance": lambda: None,
        "load_context": lambda: {"holdings": []},
        "empty_state": lambda: None,
        "content": lambda _value: None,
    }

    # Act
    portfolio.render_portfolio_workspace(handlers, lambda _module_id: False)

    # Assert
    bodies = [body for body, _kwargs in markdown_calls]
    assert len(bodies) == 1
    assert "持仓维护（数据录入）" in bodies[0]
    assert "先录入至少一只持仓" in bodies[0]
    assert "看 AI 结论" not in bodies[0]


def test_portfolio_rejects_missing_handler_before_render(monkeypatch):
    """缺少必需 handler 时，应在渲染或调用资金维护区之前明确阻断。"""
    # Arrange
    markdown_calls = capture_portfolio_markup(monkeypatch)
    calls = []
    handlers = {
        "maintenance": lambda: calls.append("maintenance"),
        "load_context": lambda: {"holdings": []},
        "empty_state": lambda: None,
    }

    # Act
    def render_without_content():
        return portfolio.render_portfolio_workspace(handlers, lambda _module_id: True)

    # Assert
    with pytest.raises(KeyError, match="页面编排缺少处理函数：content"):
        render_without_content()
    assert calls == []
    assert markdown_calls == []


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "组合页面数据加载器必须返回映射"),
        ({"holdings": {}}, "组合页面 holdings 必须是列表"),
    ],
)
def test_portfolio_rejects_invalid_context_without_calling_content(monkeypatch, payload, message):
    """加载器返回非法结构时，应在维护与内容渲染前阻断并给出精确错误。"""
    # Arrange
    capture_portfolio_markup(monkeypatch)
    calls = []
    handlers = {
        "maintenance": lambda: calls.append("maintenance"),
        "load_context": lambda: calls.append("load_context") or payload,
        "empty_state": lambda: calls.append("empty_state"),
        "content": lambda _value: calls.append("content"),
    }

    # Act
    def render_invalid_context():
        return portfolio.render_portfolio_workspace(handlers, lambda _module_id: False)

    # Assert
    with pytest.raises(TypeError, match=message):
        render_invalid_context()
    assert calls == ["load_context"]
