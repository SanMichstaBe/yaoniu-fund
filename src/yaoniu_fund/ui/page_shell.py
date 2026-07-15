"""Pure navigation and page dispatch rules for the Streamlit shell."""

from collections.abc import Callable, Mapping
from typing import Any

DEFAULT_PAGE = "操作台"
PAGE_ORDER = ("操作台", "我的组合", "基金研究", "工具箱", "设置")
PAGE_DISPLAY_NAMES = {
    "操作台": "今天",
    "我的组合": "组合",
    "基金研究": "研究",
    "工具箱": "复盘",
    "设置": "设置",
}
LEGACY_PAGE_ALIASES = {
    "提醒与工具": "工具箱",
    "今天": "操作台",
    "复盘": "工具箱",
    "复盘与提醒": "工具箱",
}


def build_navigation_options(*, show_tools: bool = True) -> tuple[str, ...]:
    """Return all stable internal navigation keys in display order.

    ``show_tools`` is retained for callers from older versions, but the solo-user
    shell now always exposes the same five destinations.
    """
    del show_tools
    return PAGE_ORDER


def navigation_page_label(page: object) -> str:
    """Return the concise user-facing label without changing the routing key."""
    if not isinstance(page, str):
        return str(page)
    return PAGE_DISPLAY_NAMES.get(page, page)


def resolve_navigation_page(page: object, *, show_tools: bool = True) -> str:
    """Migrate legacy/display names and fall back for an invalid routing key."""
    migrated_page = LEGACY_PAGE_ALIASES.get(page, page) if isinstance(page, str) else page
    options = build_navigation_options(show_tools=show_tools)
    return migrated_page if isinstance(migrated_page, str) and migrated_page in options else DEFAULT_PAGE


def dispatch_page(page: str, handlers: Mapping[str, Callable[[], Any]]) -> Any:
    """Call exactly one handler for a validated page name."""
    if page not in PAGE_ORDER:
        raise ValueError(f"不支持的页面：{page}")

    try:
        handler = handlers[page]
    except KeyError:
        raise KeyError(f"页面缺少处理函数：{page}") from None

    if not callable(handler):
        raise TypeError(f"页面处理函数不可调用：{page}")
    return handler()
