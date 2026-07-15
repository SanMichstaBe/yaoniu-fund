"""Outer orchestration shell for the portfolio workspace."""

from collections.abc import Callable, Mapping
from typing import Any

from ..components.layout import render_section_header, render_workflow_strip
from .contracts import WorkspaceHandler, require_handler

PORTFOLIO_WORKFLOW_STEPS = (
    {"badge": "1", "title": "看 AI 结论", "detail": "持仓表 AI 结论列 + 持仓助理，只信远程 AI。"},
    {"badge": "2", "title": "资产数字", "detail": "成本、市值、收益是账本事实，不是买卖指令。"},
    {"badge": "3", "title": "维护持仓", "detail": "录入、定投、待确认申购放在折叠区。"},
    {"badge": "4", "title": "本地事实", "detail": "再平衡/纪律/预算默认折叠，避免和 AI 矛盾。"},
)


def _require_portfolio_context(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError("组合页面数据加载器必须返回映射")
    holdings = value.get("holdings", [])
    if holdings is None:
        holdings = []
    if not isinstance(holdings, list):
        raise TypeError("组合页面 holdings 必须是列表")
    return value


def render_portfolio_workspace(
    handlers: Mapping[str, WorkspaceHandler],
    module_enabled: Callable[[str], bool],
) -> None:
    """Render the outer portfolio shell while legacy money handlers stay injected."""
    maintenance = require_handler(handlers, "maintenance")
    load_context = require_handler(handlers, "load_context")
    empty_state = require_handler(handlers, "empty_state")
    content = require_handler(handlers, "content")

    if module_enabled("portfolio_guide"):
        render_workflow_strip(PORTFOLIO_WORKFLOW_STEPS)

    portfolio_value = _require_portfolio_context(load_context())
    holdings = portfolio_value.get("holdings") or []
    if not holdings:
        render_section_header(
            "持仓维护（数据录入）",
            "先录入至少一只持仓，系统才会生成资产总览与 AI 判断。",
            "DATA ENTRY",
        )
        maintenance()
        empty_state()
        return

    content(portfolio_value)
    render_section_header(
        "持仓维护（低频）",
        "上方已展示日常结论与资产信息；只有新增、校准或调整计划时才需要维护这里。",
        "MAINTENANCE",
    )
    maintenance()
