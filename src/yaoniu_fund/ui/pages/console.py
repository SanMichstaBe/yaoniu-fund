"""Read-only orchestration for the daily decision console workspace."""

from collections.abc import Callable, Mapping

import streamlit as st

from ..components.guidance import render_local_conflict_banner
from ..components.layout import render_section_header, render_workflow_strip
from .contracts import WorkspaceHandler, require_handler

CONSOLE_WORKFLOW_STEPS = (
    {"badge": "1", "title": "读 AI 决策单", "detail": "只看远程 AI 的止盈/定投/加仓结论与金额。"},
    {"badge": "2", "title": "处理或跳过", "detail": "执行、跳过、复盘或记录不同意，写进决策历史。"},
    {"badge": "3", "title": "可选：本地事实", "detail": "市场读数、纪律计数、流程清单默认折叠，避免和 AI 矛盾。"},
    {"badge": "4", "title": "低频复盘", "detail": "周月复盘、健康度、导出放在最下方。"},
)


def render_console_workspace(
    handlers: Mapping[str, WorkspaceHandler],
    module_enabled: Callable[[str], bool],
) -> None:
    """Render the console shell without owning any decision or ledger behavior."""
    if module_enabled("console_guide"):
        render_workflow_strip(CONSOLE_WORKFLOW_STEPS)

    render_section_header(
        "AI 今日决策单",
        "买卖/定投/止盈只认远程 AI；本地不算第二套推荐。",
        "AI ACTIONS",
    )
    require_handler(handlers, "advisor")()

    if module_enabled("console_ledger"):
        render_section_header(
            "账本快照（数字，非结论）",
            "仅市值/收益/市场读数；不构成操作建议。",
            "TODAY SNAPSHOT",
        )
        require_handler(handlers, "ledger")()

    if not module_enabled("console_extra"):
        return

    with st.expander("本地事实材料（纪律计数 / 流程清单 / 模拟）", expanded=False):
        render_local_conflict_banner()
        st.markdown("##### 纪律线 / 预算触发计数（事实）")
        require_handler(handlers, "discipline")()
        st.markdown("##### 今日行动（事实与流程清单）")
        require_handler(handlers, "daily_review")()
        st.markdown("##### 操作前模拟器（算术预览）")
        require_handler(handlers, "pre_action")()

    render_section_header(
        "复盘与数据",
        "低频信息默认折叠，避免干扰每日 AI 决策。",
        "REVIEW",
    )
    with st.expander("阶段回顾（周 / 月复盘）", expanded=False):
        require_handler(handlers, "periodic_review")()
    with st.expander("AI 决策复盘闭环", expanded=False):
        require_handler(handlers, "decision_review")()
    with st.expander("数据源健康中心", expanded=False):
        require_handler(handlers, "data_health")()
    with st.expander("投资仪表盘（长期）", expanded=False):
        require_handler(handlers, "investment_dashboard")()
    with st.expander("复盘报告导出", expanded=False):
        require_handler(handlers, "report_export")()
    with st.expander("市场详情（全球市场 / 赛道热度 / 最近升级 · 本地读数）", expanded=False):
        st.caption("市场情绪、价格分位仅为客观读数，不是买卖指令；结论仍看上方 AI 决策单。")
        require_handler(handlers, "market_dashboard")()
