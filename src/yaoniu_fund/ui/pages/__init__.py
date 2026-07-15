"""Streamlit page orchestration modules."""

from .console import CONSOLE_WORKFLOW_STEPS, render_console_workspace
from .portfolio import PORTFOLIO_WORKFLOW_STEPS, render_portfolio_workspace
from .portfolio_dca import (
    DCAHistoryView,
    build_dca_event_history_row,
    build_dca_history_row,
    build_dca_history_view,
    render_dca_history,
    summarize_dca_events,
    summarize_dca_records,
)
from .portfolio_facts import render_portfolio_facts_workspace
from .portfolio_management import (
    PortfolioActionResult,
    build_holding_options,
    parse_selected_holding_codes,
    render_portfolio_management,
)
from .portfolio_overview import (
    AI_HOLDING_TAG_STYLES,
    build_holdings_table_html,
    build_portfolio_summary_html,
    render_portfolio_overview,
    select_previous_snapshot,
)
from .workspaces import (
    RESEARCH_BASE_TABS,
    RESEARCH_WORKFLOW_STEPS,
    SETTINGS_BASE_TABS,
    SETTINGS_OPTIONAL_TABS,
    TOOLS_TABS,
    build_research_tabs,
    build_settings_tabs,
    build_tools_tabs,
    render_research_workspace,
    render_settings_workspace,
    render_tools_workspace,
)

__all__ = [
    "CONSOLE_WORKFLOW_STEPS",
    "AI_HOLDING_TAG_STYLES",
    "PORTFOLIO_WORKFLOW_STEPS",
    "DCAHistoryView",
    "PortfolioActionResult",
    "RESEARCH_BASE_TABS",
    "RESEARCH_WORKFLOW_STEPS",
    "SETTINGS_BASE_TABS",
    "SETTINGS_OPTIONAL_TABS",
    "TOOLS_TABS",
    "build_research_tabs",
    "build_settings_tabs",
    "build_tools_tabs",
    "build_holdings_table_html",
    "build_holding_options",
    "build_dca_event_history_row",
    "build_dca_history_row",
    "build_dca_history_view",
    "build_portfolio_summary_html",
    "render_console_workspace",
    "render_dca_history",
    "render_portfolio_facts_workspace",
    "render_portfolio_management",
    "render_portfolio_overview",
    "render_portfolio_workspace",
    "render_research_workspace",
    "render_settings_workspace",
    "render_tools_workspace",
    "select_previous_snapshot",
    "parse_selected_holding_codes",
    "summarize_dca_events",
    "summarize_dca_records",
]
