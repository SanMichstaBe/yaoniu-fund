"""Read-only Streamlit orchestration for research, tools, and settings workspaces."""

from collections.abc import Callable, Mapping

import streamlit as st

from ..components.layout import render_section_header, render_workflow_strip
from .contracts import WorkspaceHandler, require_handler

WorkspaceTab = tuple[str, WorkspaceHandler]

RESEARCH_ACTIVE_TAB_KEY = "research_workspace_active_tab"
RESEARCH_TARGET_TAB_KEY = "research_workspace_target_tab"
TOOLS_ACTIVE_TAB_KEY = "tools_workspace_active_tab"
TOOLS_TARGET_TAB_KEY = "tools_workspace_target_tab"
SETTINGS_ACTIVE_TAB_KEY = "settings_workspace_active_tab"
SETTINGS_TARGET_TAB_KEY = "settings_workspace_target_tab"

RESEARCH_BASE_TABS = (
    ("单只分析", "fund_analyzer"),
    ("观察列表", "personal_watchlist"),
)
RESEARCH_WORKFLOW_STEPS = (
    {"badge": "1", "title": "单只问 AI", "detail": "能不能买 / 能不能定投。"},
    {"badge": "2", "title": "观察列表", "detail": "粘贴代码收藏，进今日决策事实包。"},
    {"badge": "3", "title": "净值事实", "detail": "年化/回撤/夏普默认折叠。"},
    {"badge": "4", "title": "可选对比", "detail": "两只净值统计对比（非买卖结论）。"},
)
TOOLS_TABS = (
    ("市场温度", "valuation_alert"),
    ("复盘计划", "decision_plan_tracker"),
    ("决策历史", "decision_history"),
    ("提醒收件箱", "system_alerts"),
    ("定投测算", "dca_calculator"),
    ("提醒规则", "custom_alert_rules"),
)
SETTINGS_BASE_TABS = (
    ("AI 设置", "ai_settings"),
    ("界面设置", "ui_settings"),
    ("备份与恢复", "backup_restore"),
)
SETTINGS_OPTIONAL_TABS = (
    ("settings_email", "邮件设置", "email_settings"),
    ("settings_governance", "本地体检", "local_governance"),
    ("settings_beginner", "新手指南", "beginner_guide"),
)


def build_tools_tabs(handlers: Mapping[str, WorkspaceHandler]) -> tuple[WorkspaceTab, ...]:
    """Build the stable tools tab sequence from injected handlers."""
    return tuple((label, require_handler(handlers, key)) for label, key in TOOLS_TABS)


def build_research_tabs(
    handlers: Mapping[str, WorkspaceHandler],
    module_enabled: Callable[[str], bool],
) -> tuple[WorkspaceTab, ...]:
    """Build research tabs while preserving the optional comparison switch."""
    tabs = [(label, require_handler(handlers, key)) for label, key in RESEARCH_BASE_TABS]
    if module_enabled("research_compare"):
        tabs.append(("基金对比", require_handler(handlers, "fund_compare")))
    return tuple(tabs)


def build_settings_tabs(
    handlers: Mapping[str, WorkspaceHandler],
    module_enabled: Callable[[str], bool],
) -> tuple[WorkspaceTab, ...]:
    """Build settings tabs while preserving the existing optional module order."""
    tabs = [
        (label, require_handler(handlers, key))
        for label, key in SETTINGS_BASE_TABS[:2]
    ]
    if module_enabled("settings_email"):
        tabs.append((SETTINGS_OPTIONAL_TABS[0][1], require_handler(handlers, SETTINGS_OPTIONAL_TABS[0][2])))
    tabs.append((SETTINGS_BASE_TABS[2][0], require_handler(handlers, SETTINGS_BASE_TABS[2][1])))
    for module_id, label, key in SETTINGS_OPTIONAL_TABS[1:]:
        if module_enabled(module_id):
            tabs.append((label, require_handler(handlers, key)))
    return tuple(tabs)


def _resolve_active_tab(
    labels: tuple[str, ...],
    *,
    active_key: str,
    target_key: str,
) -> str:
    """Resolve persistent selection and consume an optional external jump target."""
    if not labels:
        raise ValueError("工作区至少需要一个子页")

    target = st.session_state.pop(target_key, None)
    if target is not None:
        if target not in labels:
            available = "、".join(labels)
            raise ValueError(f"工作区目标子页不存在：{target}；可选：{available}")
        st.session_state[active_key] = target

    active = st.session_state.get(active_key)
    if active not in labels:
        active = labels[0]
        st.session_state[active_key] = active
    return active


def _render_tabs(
    tabs: tuple[WorkspaceTab, ...],
    *,
    active_key: str,
    target_key: str,
) -> None:
    """Render one selected workspace handler instead of eagerly running every tab."""
    labels = tuple(label for label, _ in tabs)
    active = _resolve_active_tab(labels, active_key=active_key, target_key=target_key)
    selected = st.segmented_control(
        "子页导航",
        labels,
        key=active_key,
        selection_mode="single",
        label_visibility="collapsed",
        width="stretch",
    )
    if selected is None:
        selected = active
    if selected not in labels:
        raise RuntimeError(f"Streamlit 返回了未知子页：{selected}")

    selected_index = labels.index(selected)
    tabs[selected_index][1]()


def render_tools_workspace(handlers: Mapping[str, WorkspaceHandler]) -> None:
    """Render tools navigation without owning any underlying business action."""
    render_section_header(
        "复盘与提醒",
        "计划、提醒、决策历史和测算集中在这里；今天页面只保留真正需要处理的事项。",
        "REVIEW",
    )
    _render_tabs(
        build_tools_tabs(handlers),
        active_key=TOOLS_ACTIVE_TAB_KEY,
        target_key=TOOLS_TARGET_TAB_KEY,
    )


def render_research_workspace(
    handlers: Mapping[str, WorkspaceHandler],
    module_enabled: Callable[[str], bool],
) -> None:
    """Render research navigation without owning analysis or watchlist behavior."""
    if module_enabled("console_guide"):
        render_workflow_strip(RESEARCH_WORKFLOW_STEPS)
    render_section_header(
        "研究入口（个人）",
        "买卖只信远程 AI；找标的请用观察列表，不要本地打分表。",
        "RESEARCH FLOW",
    )
    _render_tabs(
        build_research_tabs(handlers, module_enabled),
        active_key=RESEARCH_ACTIVE_TAB_KEY,
        target_key=RESEARCH_TARGET_TAB_KEY,
    )


def render_settings_workspace(
    handlers: Mapping[str, WorkspaceHandler],
    module_enabled: Callable[[str], bool],
) -> None:
    """Render settings navigation without owning any configuration write."""
    render_section_header(
        "本机设置",
        "管理远程 AI、邮箱通知、备份恢复和本地密钥状态。",
        "LOCAL SETTINGS",
    )
    _render_tabs(
        build_settings_tabs(handlers, module_enabled),
        active_key=SETTINGS_ACTIVE_TAB_KEY,
        target_key=SETTINGS_TARGET_TAB_KEY,
    )
