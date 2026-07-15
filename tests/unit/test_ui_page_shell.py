"""页面路由壳的纯逻辑单元测试。"""

import pytest

from yaoniu_fund.ui.page_shell import (
    PAGE_DISPLAY_NAMES,
    PAGE_ORDER,
    build_navigation_options,
    dispatch_page,
    navigation_page_label,
    resolve_navigation_page,
)
from yaoniu_fund.ui.preferences import UI_MODULE_DEFS, is_module_on


def test_navigation_always_returns_five_stable_internal_keys():
    """无论旧显隐参数为何，导航都应返回固定的五个内部路由键。"""
    # Arrange
    expected = ("操作台", "我的组合", "基金研究", "工具箱", "设置")

    # Act
    enabled_options = build_navigation_options(show_tools=True)
    disabled_options = build_navigation_options(show_tools=False)

    # Assert
    assert enabled_options == expected
    assert disabled_options == expected
    assert PAGE_ORDER == expected


def test_navigation_labels_are_concise_without_changing_internal_keys():
    """侧栏显示名应精简为今天与复盘，内部路由键保持兼容。"""
    # Arrange
    expected_labels = ("今天", "组合", "研究", "复盘", "设置")

    # Act
    labels = tuple(navigation_page_label(page) for page in PAGE_ORDER)

    # Assert
    assert labels == expected_labels
    assert PAGE_DISPLAY_NAMES["操作台"] == "今天"
    assert PAGE_DISPLAY_NAMES["工具箱"] == "复盘"


def test_legacy_tools_page_always_migrates_to_toolbox():
    """旧工具页名称应迁移到固定可见的工具箱内部路由。"""
    # Arrange
    legacy_page = "提醒与工具"

    # Act
    enabled_page = resolve_navigation_page(legacy_page, show_tools=True)
    disabled_page = resolve_navigation_page(legacy_page, show_tools=False)

    # Assert
    assert enabled_page == "工具箱"
    assert disabled_page == "工具箱"


def test_display_names_resolve_back_to_internal_navigation_keys():
    """显示名进入会话状态时，应恢复为可分发的内部路由键。"""
    # Arrange
    display_pages = ("今天", "复盘", "复盘与提醒")

    # Act
    pages = [resolve_navigation_page(page, show_tools=False) for page in display_pages]

    # Assert
    assert pages == ["操作台", "工具箱", "工具箱"]


def test_removed_tools_visibility_preference_cannot_hide_navigation():
    """旧偏好中的 page_tools=false 不应继续隐藏固定的复盘入口。"""
    # Arrange
    configured_ids = {item["id"] for item in UI_MODULE_DEFS}
    legacy_prefs = {"modules": {"page_tools": False}}

    # Act
    tools_visible = is_module_on("page_tools", legacy_prefs)

    # Assert
    assert "page_tools" not in configured_ids
    assert tools_visible is True


def test_unknown_navigation_page_falls_back_to_console():
    """当导航值非法时，应安全回退到操作台。"""
    # Arrange
    unknown_page = "不存在的页面"

    # Act
    page = resolve_navigation_page(unknown_page, show_tools=True)

    # Assert
    assert page == "操作台"


def test_non_string_navigation_values_fall_back_to_console():
    """当导航状态为 None 或不可哈希对象时，应安全回退到操作台。"""
    # Arrange
    corrupted_pages = (None, ["设置"])

    # Act
    pages = [resolve_navigation_page(page, show_tools=True) for page in corrupted_pages]

    # Assert
    assert pages == ["操作台", "操作台"]


def test_dispatch_calls_only_selected_page_handler():
    """当页面合法时，应只调用目标页面处理器并返回其结果。"""
    # Arrange
    calls = []
    handlers = {
        "操作台": lambda: calls.append("操作台") or "console-result",
        "设置": lambda: calls.append("设置") or "settings-result",
    }

    # Act
    result = dispatch_page("设置", handlers)

    # Assert
    assert result == "settings-result"
    assert calls == ["设置"]


def test_dispatch_rejects_missing_selected_page_handler():
    """当目标页面缺少处理器时，应明确抛出缺失页面错误。"""
    # Arrange
    handlers = {"操作台": lambda: None}

    # Act
    def dispatch_missing_handler():
        return dispatch_page("设置", handlers)

    # Assert
    with pytest.raises(KeyError, match="页面缺少处理函数：设置"):
        dispatch_missing_handler()


def test_dispatch_rejects_non_callable_selected_page_handler():
    """当目标页面处理器不可调用时，应明确阻断分发。"""
    # Arrange
    handlers = {"设置": "not-callable"}

    # Act
    def dispatch_invalid_handler():
        return dispatch_page("设置", handlers)

    # Assert
    with pytest.raises(TypeError, match="页面处理函数不可调用：设置"):
        dispatch_invalid_handler()


def test_dispatch_rejects_unknown_page_before_handler_lookup():
    """当分发入口收到未知页面时，应在查找处理器前明确阻断。"""
    # Arrange
    handlers = {"不存在的页面": lambda: "unexpected-result"}

    # Act
    def dispatch_unknown_page():
        return dispatch_page("不存在的页面", handlers)

    # Assert
    with pytest.raises(ValueError, match="不支持的页面：不存在的页面"):
        dispatch_unknown_page()
