"""Streamlit 无状态布局组件测试。"""

from yaoniu_fund.ui.components import layout


def capture_markdown(monkeypatch):
    """Capture rendered HTML and Streamlit keyword arguments."""
    calls = []

    def fake_markdown(body, **kwargs):
        calls.append((body, kwargs))

    monkeypatch.setattr(layout.st, "markdown", fake_markdown)
    return calls


def test_page_header_uses_clear_title_and_subtitle_only(monkeypatch):
    """今天页头应只保留标题与副标题，不再渲染静态标签或伪状态点。"""
    # Arrange
    calls = capture_markdown(monkeypatch)

    # Act
    layout.render_page_header("操作台")

    # Assert
    assert len(calls) == 1
    body, kwargs = calls[0]
    assert '<div class="app-title">今天</div>' in body
    assert "先看今天最该做的一件事" in body
    assert "app-kicker" not in body
    assert "app-chip" not in body
    assert "app-status" not in body
    assert kwargs == {"unsafe_allow_html": True}


def test_tools_header_uses_review_and_reminder_display_title(monkeypatch):
    """工具箱内部路由应显示为更贴近日常任务的复盘与提醒。"""
    # Arrange
    calls = capture_markdown(monkeypatch)

    # Act
    layout.render_page_header("工具箱")

    # Assert
    body, _ = calls[0]
    assert '<div class="app-title">复盘与提醒</div>' in body
    assert "集中查看计划、提醒、决策历史与回测结果" in body
    assert ">工具箱<" not in body


def test_section_header_escapes_all_user_visible_fields(monkeypatch):
    """区块标题、提示和 kicker 中的 HTML 必须全部转义。"""
    # Arrange
    calls = capture_markdown(monkeypatch)

    # Act
    layout.render_section_header("<b>标题</b>", hint='提示 "内容"', kicker="A&B")

    # Assert
    assert len(calls) == 1
    body, kwargs = calls[0]
    assert "&lt;b&gt;标题&lt;/b&gt;" in body
    assert "提示 &quot;内容&quot;" in body
    assert "A&amp;B" in body
    assert kwargs == {"unsafe_allow_html": True}


def test_workflow_strip_escapes_each_step_without_mutating_input(monkeypatch):
    """流程条应转义每个字段，并保持调用方步骤数据不变。"""
    # Arrange
    calls = capture_markdown(monkeypatch)
    steps = [{"badge": "<1>", "title": "A&B", "detail": 'say "ok"'}]

    # Act
    layout.render_workflow_strip(steps)

    # Assert
    body, kwargs = calls[0]
    assert "&lt;1&gt;" in body
    assert "A&amp;B" in body
    assert "say &quot;ok&quot;" in body
    assert steps == [{"badge": "<1>", "title": "A&B", "detail": 'say "ok"'}]
    assert kwargs == {"unsafe_allow_html": True}
