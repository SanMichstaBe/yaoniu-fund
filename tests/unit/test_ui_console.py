"""操作台页面编排壳测试。"""

import pytest

from yaoniu_fund.ui.pages import console


def capture_console_streamlit(monkeypatch):
    """Capture real console markup and fake only Streamlit containers."""
    markdown_calls = []
    warning_calls = []
    caption_calls = []
    expander_calls = []
    events = []

    class FakeExpander:
        def __init__(self, label):
            self.label = label

        def __enter__(self):
            events.append(("enter", self.label))
            return self

        def __exit__(self, exc_type, exc, traceback):
            events.append(("exit", self.label))
            return False

    def fake_expander(label, **kwargs):
        expander_calls.append((label, kwargs))
        return FakeExpander(label)

    monkeypatch.setattr(console.st, "markdown", lambda body, **kwargs: markdown_calls.append((body, kwargs)))
    monkeypatch.setattr(console.st, "warning", lambda body, **kwargs: warning_calls.append((body, kwargs)))
    monkeypatch.setattr(console.st, "caption", lambda body, **kwargs: caption_calls.append((body, kwargs)))
    monkeypatch.setattr(console.st, "expander", fake_expander)
    return markdown_calls, warning_calls, caption_calls, expander_calls, events


def test_console_minimal_mode_calls_only_advisor_handler(monkeypatch):
    """账本与扩展区均关闭时，操作台应只调用 AI 决策单处理器。"""
    # Arrange
    markdown_calls, warning_calls, caption_calls, expander_calls, _events = capture_console_streamlit(monkeypatch)
    calls = []
    checked_modules = []
    handlers = {"advisor": lambda: calls.append("advisor")}

    def module_enabled(module_id):
        checked_modules.append(module_id)
        return False

    # Act
    console.render_console_workspace(handlers, module_enabled)

    # Assert
    assert calls == ["advisor"]
    assert checked_modules == ["console_guide", "console_ledger", "console_extra"]
    assert len(markdown_calls) == 1
    assert "AI 今日决策单" in markdown_calls[0][0]
    assert warning_calls == []
    assert caption_calls == []
    assert expander_calls == []


def test_console_daily_mode_adds_ledger_without_loading_extra_handlers(monkeypatch):
    """日常模式应调用 AI 与账本处理器，但不要求任何低频处理器。"""
    # Arrange
    markdown_calls, _warnings, _captions, expander_calls, _events = capture_console_streamlit(monkeypatch)
    calls = []
    handlers = {
        "advisor": lambda: calls.append("advisor"),
        "ledger": lambda: calls.append("ledger"),
    }
    enabled_modules = {"console_ledger"}

    # Act
    console.render_console_workspace(handlers, lambda module_id: module_id in enabled_modules)

    # Assert
    assert calls == ["advisor", "ledger"]
    assert len(markdown_calls) == 2
    assert "AI 今日决策单" in markdown_calls[0][0]
    assert "账本快照（数字，非结论）" in markdown_calls[1][0]
    assert expander_calls == []


def test_console_full_mode_preserves_all_sections_and_handler_order(monkeypatch):
    """完整模式应按原顺序渲染流程条、账本、本地材料和六个低频折叠区。"""
    # Arrange
    markdown_calls, warning_calls, caption_calls, expander_calls, events = capture_console_streamlit(monkeypatch)
    handler_order = (
        "advisor",
        "ledger",
        "discipline",
        "daily_review",
        "pre_action",
        "periodic_review",
        "decision_review",
        "data_health",
        "investment_dashboard",
        "report_export",
        "market_dashboard",
    )
    calls = []
    checked_modules = []
    handlers = {key: (lambda current=key: calls.append(current)) for key in handler_order}

    def module_enabled(module_id):
        checked_modules.append(module_id)
        return True

    # Act
    console.render_console_workspace(handlers, module_enabled)

    # Assert
    expected_expanders = [
        "本地事实材料（纪律计数 / 流程清单 / 模拟）",
        "阶段回顾（周 / 月复盘）",
        "AI 决策复盘闭环",
        "数据源健康中心",
        "投资仪表盘（长期）",
        "复盘报告导出",
        "市场详情（全球市场 / 赛道热度 / 最近升级 · 本地读数）",
    ]
    assert calls == list(handler_order)
    assert checked_modules == ["console_guide", "console_ledger", "console_extra"]
    assert expander_calls == [(label, {"expanded": False}) for label in expected_expanders]
    assert events == [event for label in expected_expanders for event in (("enter", label), ("exit", label))]
    assert any("读 AI 决策单" in body for body, _kwargs in markdown_calls)
    assert any("复盘与数据" in body for body, _kwargs in markdown_calls)
    assert len(warning_calls) == 1
    assert "以 AI 结论为准" in warning_calls[0][0]
    assert len(caption_calls) == 1
    assert "市场情绪" in caption_calls[0][0]


def test_console_rejects_missing_primary_advisor_handler(monkeypatch):
    """操作台缺少首要 AI handler 时，应在进入可选区前明确阻断。"""
    # Arrange
    capture_console_streamlit(monkeypatch)

    # Act
    def render_without_advisor():
        return console.render_console_workspace({}, lambda _module_id: False)

    # Assert
    with pytest.raises(KeyError, match="页面编排缺少处理函数：advisor"):
        render_without_advisor()
