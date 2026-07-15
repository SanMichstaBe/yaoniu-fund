"""研究、工具箱与设置页面按需编排测试。"""

import pytest

from yaoniu_fund.ui.pages import workspaces


def make_handlers(keys):
    """Build stable handler spies keyed by workspace contract names."""
    return {key: (lambda current=key: current) for key in keys}


_USE_SESSION_SELECTION = object()


def capture_workspace_streamlit(monkeypatch, *, state=None, control_result=_USE_SESSION_SELECTION):
    """Capture workspace markup while preserving deterministic widget state."""
    session_state = state if state is not None else {}
    control_calls = []
    markdown_calls = []

    def fake_segmented_control(label, options, **kwargs):
        control_calls.append({"label": label, "options": tuple(options), **kwargs})
        selected = session_state.get(kwargs["key"]) if control_result is _USE_SESSION_SELECTION else control_result
        if selected is not None:
            session_state[kwargs["key"]] = selected
        return selected

    def fake_markdown(body, **kwargs):
        markdown_calls.append((body, kwargs))

    monkeypatch.setattr(workspaces.st, "session_state", session_state)
    monkeypatch.setattr(workspaces.st, "segmented_control", fake_segmented_control)
    monkeypatch.setattr(workspaces.st, "markdown", fake_markdown)
    return session_state, control_calls, markdown_calls


def test_research_tabs_hide_comparison_when_optional_module_is_disabled():
    """基金对比关闭时，研究页应只展示单只分析和观察列表。"""
    # Arrange
    handlers = make_handlers(("fund_analyzer", "personal_watchlist"))
    checked_modules = []

    def module_enabled(module_id):
        checked_modules.append(module_id)
        return False

    # Act
    tabs = workspaces.build_research_tabs(handlers, module_enabled)

    # Assert
    assert tuple(label for label, _ in tabs) == ("单只分析", "观察列表")
    assert tuple(handler() for _, handler in tabs) == ("fund_analyzer", "personal_watchlist")
    assert checked_modules == ["research_compare"]


def test_research_tabs_append_comparison_when_optional_module_is_enabled():
    """基金对比开启时，应追加在两个基础研究页签之后。"""
    # Arrange
    keys = ("fund_analyzer", "personal_watchlist", "fund_compare")
    handlers = make_handlers(keys)

    # Act
    tabs = workspaces.build_research_tabs(handlers, lambda _module_id: True)

    # Assert
    assert tuple(label for label, _ in tabs) == ("单只分析", "观察列表", "基金对比")
    assert tuple(handler() for _, handler in tabs) == keys


def test_render_research_workspace_shows_guide_and_only_calls_default_handler(monkeypatch):
    """研究引导开启时，应先渲染流程条且只执行默认子页。"""
    # Arrange
    state, control_calls, markdown_calls = capture_workspace_streamlit(monkeypatch)
    calls = []
    checked_modules = []
    handlers = {
        key: (lambda current=key: calls.append(current))
        for key in ("fund_analyzer", "personal_watchlist", "fund_compare")
    }

    def module_enabled(module_id):
        checked_modules.append(module_id)
        return True

    # Act
    workspaces.render_research_workspace(handlers, module_enabled)

    # Assert
    expected_labels = ("单只分析", "观察列表", "基金对比")
    assert calls == ["fund_analyzer"]
    assert checked_modules == ["console_guide", "research_compare"]
    assert state[workspaces.RESEARCH_ACTIVE_TAB_KEY] == "单只分析"
    assert control_calls == [
        {
            "label": "子页导航",
            "options": expected_labels,
            "key": workspaces.RESEARCH_ACTIVE_TAB_KEY,
            "selection_mode": "single",
            "label_visibility": "collapsed",
            "width": "stretch",
        }
    ]
    assert len(markdown_calls) == 2
    assert "单只问 AI" in markdown_calls[0][0]
    assert "研究入口（个人）" in markdown_calls[1][0]


def test_render_research_workspace_skips_guide_when_module_is_disabled(monkeypatch):
    """研究引导关闭时，应只渲染页面标题和两个基础页签。"""
    # Arrange
    _state, control_calls, markdown_calls = capture_workspace_streamlit(monkeypatch)
    calls = []
    handlers = {
        key: (lambda current=key: calls.append(current))
        for key in ("fund_analyzer", "personal_watchlist")
    }

    # Act
    workspaces.render_research_workspace(handlers, lambda _module_id: False)

    # Assert
    assert control_calls[0]["options"] == ("单只分析", "观察列表")
    assert calls == ["fund_analyzer"]
    assert len(markdown_calls) == 1
    assert "workflow-strip" not in markdown_calls[0][0]
    assert "研究入口（个人）" in markdown_calls[0][0]


def test_render_research_workspace_consumes_external_target_and_only_calls_target_handler(monkeypatch):
    """外部指定观察列表时，应一次性消费跳转目标且只执行该子页。"""
    # Arrange
    state = {workspaces.RESEARCH_TARGET_TAB_KEY: "观察列表"}
    state, _control_calls, _markdown_calls = capture_workspace_streamlit(monkeypatch, state=state)
    calls = []
    handlers = {
        key: (lambda current=key: calls.append(current))
        for key in ("fund_analyzer", "personal_watchlist")
    }

    # Act
    workspaces.render_research_workspace(handlers, lambda _module_id: False)

    # Assert
    assert calls == ["personal_watchlist"]
    assert state[workspaces.RESEARCH_ACTIVE_TAB_KEY] == "观察列表"
    assert workspaces.RESEARCH_TARGET_TAB_KEY not in state


def test_tools_tabs_keep_stable_labels_and_handler_order():
    """工具箱应保持六个页签及其处理器的固定顺序。"""
    # Arrange
    keys = tuple(key for _, key in workspaces.TOOLS_TABS)
    handlers = make_handlers(keys)

    # Act
    tabs = workspaces.build_tools_tabs(handlers)

    # Assert
    assert tuple(label for label, _ in tabs) == (
        "市场温度",
        "复盘计划",
        "决策历史",
        "提醒收件箱",
        "定投测算",
        "提醒规则",
    )
    assert tuple(handler() for _, handler in tabs) == keys


def test_settings_tabs_keep_only_base_items_when_optional_modules_are_disabled():
    """设置可选模块关闭时，应保留 AI、界面和备份三个基础子页。"""
    # Arrange
    handlers = make_handlers(("ai_settings", "ui_settings", "backup_restore"))
    checked_modules = []

    def module_enabled(module_id):
        checked_modules.append(module_id)
        return False

    # Act
    tabs = workspaces.build_settings_tabs(handlers, module_enabled)

    # Assert
    assert tuple(label for label, _ in tabs) == ("AI 设置", "界面设置", "备份与恢复")
    assert checked_modules == ["settings_email", "settings_governance", "settings_beginner"]


def test_settings_tabs_insert_all_optional_items_in_existing_order():
    """设置可选模块全部开启时，应保持邮件、备份、体检和新手指南顺序。"""
    # Arrange
    keys = (
        "ai_settings",
        "ui_settings",
        "email_settings",
        "backup_restore",
        "local_governance",
        "beginner_guide",
    )
    handlers = make_handlers(keys)

    # Act
    tabs = workspaces.build_settings_tabs(handlers, lambda _module_id: True)

    # Assert
    assert tuple(label for label, _ in tabs) == (
        "AI 设置",
        "界面设置",
        "邮件设置",
        "备份与恢复",
        "本地体检",
        "新手指南",
    )
    assert tuple(handler() for _, handler in tabs) == keys


def test_active_workspace_tab_rejects_missing_handler():
    """启用页签缺少处理器时，应明确报出契约键。"""
    # Arrange
    handlers = make_handlers(("ai_settings", "ui_settings", "backup_restore"))

    # Act
    def build_with_missing_email_handler():
        return workspaces.build_settings_tabs(handlers, lambda module_id: module_id == "settings_email")

    # Assert
    with pytest.raises(KeyError, match="页面编排缺少处理函数：email_settings"):
        build_with_missing_email_handler()


def test_active_workspace_tab_rejects_non_callable_handler():
    """启用页签处理器不可调用时，应阻断页面编排。"""
    # Arrange
    handlers = make_handlers(tuple(key for _, key in workspaces.TOOLS_TABS))
    handlers["system_alerts"] = "not-callable"

    # Act
    def build_with_invalid_handler():
        return workspaces.build_tools_tabs(handlers)

    # Assert
    with pytest.raises(TypeError, match="页面编排处理函数不可调用：system_alerts"):
        build_with_invalid_handler()


def test_render_tools_workspace_only_calls_selected_handler(monkeypatch):
    """渲染工具箱时，应只调用用户当前选中的处理器。"""
    # Arrange
    state = {workspaces.TOOLS_ACTIVE_TAB_KEY: "定投测算"}
    _state, control_calls, markdown_calls = capture_workspace_streamlit(monkeypatch, state=state)
    calls = []
    handlers = {
        key: (lambda current=key: calls.append(current))
        for _, key in workspaces.TOOLS_TABS
    }

    # Act
    workspaces.render_tools_workspace(handlers)

    # Assert
    assert control_calls[0]["options"] == tuple(label for label, _ in workspaces.TOOLS_TABS)
    assert calls == ["dca_calculator"]
    assert len(markdown_calls) == 1
    assert "复盘与提醒" in markdown_calls[0][0]
    assert markdown_calls[0][1] == {"unsafe_allow_html": True}


def test_render_settings_workspace_falls_back_when_saved_optional_tab_is_hidden(monkeypatch):
    """已保存的可选子页被关闭时，应回退到首页且不调用隐藏处理器。"""
    # Arrange
    calls = []
    state = {workspaces.SETTINGS_ACTIVE_TAB_KEY: "邮件设置"}
    state, _control_calls, _markdown_calls = capture_workspace_streamlit(monkeypatch, state=state)
    handlers = {
        "ai_settings": lambda: calls.append("ai_settings"),
        "ui_settings": lambda: calls.append("ui_settings"),
        "backup_restore": lambda: calls.append("backup_restore"),
    }

    # Act
    workspaces.render_settings_workspace(handlers, lambda _module_id: False)

    # Assert
    assert state[workspaces.SETTINGS_ACTIVE_TAB_KEY] == "AI 设置"
    assert calls == ["ai_settings"]


def test_workspace_render_rejects_unknown_external_target_before_calling_handler(monkeypatch):
    """外部目标不存在时，应列出可选子页并阻断任何处理器。"""
    # Arrange
    calls = []
    state = {"target": "不存在"}
    capture_workspace_streamlit(monkeypatch, state=state)
    tabs = (("第一页", lambda: calls.append("first")), ("第二页", lambda: calls.append("second")))

    # Act
    def render_unknown_target():
        return workspaces._render_tabs(tabs, active_key="active", target_key="target")

    # Assert
    with pytest.raises(ValueError, match="工作区目标子页不存在：不存在；可选：第一页、第二页"):
        render_unknown_target()
    assert "target" not in state
    assert calls == []


def test_workspace_render_rejects_unknown_widget_selection(monkeypatch):
    """Streamlit 返回未知选项时，应阻断处理器以避免误执行。"""
    # Arrange
    calls = []
    capture_workspace_streamlit(monkeypatch, control_result="第三页")
    tabs = (("第一页", lambda: calls.append("first")), ("第二页", lambda: calls.append("second")))

    # Act
    def render_unknown_selection():
        return workspaces._render_tabs(tabs, active_key="active", target_key="target")

    # Assert
    with pytest.raises(RuntimeError, match="Streamlit 返回了未知子页：第三页"):
        render_unknown_selection()
    assert calls == []


def test_workspace_render_rejects_empty_tab_sequence(monkeypatch):
    """工作区没有任何子页时，应在渲染控件前明确报错。"""
    # Arrange
    _state, control_calls, _markdown_calls = capture_workspace_streamlit(monkeypatch)

    # Act
    def render_empty_workspace():
        return workspaces._render_tabs((), active_key="active", target_key="target")

    # Assert
    with pytest.raises(ValueError, match="工作区至少需要一个子页"):
        render_empty_workspace()
    assert control_calls == []


def test_workspace_render_uses_resolved_active_tab_when_widget_returns_none(monkeypatch):
    """分段控件暂无返回值时，应保持当前选择且只执行该处理器。"""
    # Arrange
    calls = []
    state = {"active": "第二页"}
    capture_workspace_streamlit(monkeypatch, state=state, control_result=None)
    tabs = (("第一页", lambda: calls.append("first")), ("第二页", lambda: calls.append("second")))

    # Act
    workspaces._render_tabs(tabs, active_key="active", target_key="target")

    # Assert
    assert calls == ["second"]
