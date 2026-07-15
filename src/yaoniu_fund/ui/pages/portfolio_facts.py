"""Pure display models and effect-aware orchestration for local portfolio facts."""

from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from ..components.layout import render_section_header
from ..presentation import esc, portfolio_signed_number, portfolio_tone
from .contracts import WorkspaceHandler, require_handler

ALLOCATION_COLORS = ("#111827", "#2563eb", "#15803d", "#b45309", "#64748b")


def build_allocation_chart_model(allocation: Mapping[str, Any]) -> dict[str, list[Any]]:
    """Build stable Plotly inputs without calculating or mutating allocation facts."""
    if not isinstance(allocation, Mapping):
        raise TypeError("资产配置数据必须是映射")
    return {
        "names": list(allocation.keys()),
        "values": list(allocation.values()),
    }


def build_portfolio_structure_html(analysis: Mapping[str, Any]) -> dict[str, str]:
    """Build escaped structure cards with China-market profit color classes."""
    if not isinstance(analysis, Mapping):
        raise TypeError("组合结构分析必须是映射")
    categories = analysis.get("categories") or {}
    risk = analysis.get("risk") or {}
    if not isinstance(categories, Mapping):
        raise TypeError("组合结构 categories 必须是映射")
    if not isinstance(risk, Mapping):
        raise TypeError("组合结构 risk 必须是映射")
    if not risk:
        raise ValueError("组合结构缺少 risk 数据")

    category_cards = ""
    for category, info in categories.items():
        if not isinstance(info, Mapping):
            raise TypeError("组合结构分类项必须是映射")
        category_cards += (
            '<div class="portfolio-mini-card">'
            '<div class="portfolio-mini-label">' + esc(category) + "</div>"
            '<div class="portfolio-mini-value">' + f"{info['pct']:.0f}" + "%</div>"
            '<div class="portfolio-summary-note">'
            + str(info["count"])
            + "只 | "
            + f"{info['value']:,.0f}"
            + "元</div>"
            "</div>"
        )

    risk_tone = portfolio_tone(risk["total_profit"])
    risk_cards = (
        '<div class="portfolio-diagnostic-grid">'
        '<div class="portfolio-mini-card"><div class="portfolio-mini-label">总市值</div>'
        '<div class="portfolio-mini-value">' + f"{risk['total_value']:,.0f}" + " 元</div></div>"
        '<div class="portfolio-mini-card"><div class="portfolio-mini-label">总收益</div>'
        '<div class="portfolio-mini-value '
        + risk_tone
        + '">'
        + portfolio_signed_number(risk["total_profit"], 0)
        + " 元</div></div>"
        '<div class="portfolio-mini-card"><div class="portfolio-mini-label">收益率</div>'
        '<div class="portfolio-mini-value '
        + risk_tone
        + '">'
        + portfolio_signed_number(risk["total_pct"], 2)
        + "%</div></div>"
        '<div class="portfolio-mini-card"><div class="portfolio-mini-label">最大单只占比</div>'
        '<div class="portfolio-mini-value">' + f"{risk['max_single_pct']:.1f}" + "%</div></div>"
        "</div>"
    )
    return {
        "category_cards_html": '<div class="portfolio-diagnostic-grid">' + category_cards + "</div>",
        "risk_cards_html": risk_cards,
    }


def build_rebalance_table_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Format rebalance arithmetic rows without changing the calculator output."""
    result = []
    for row in rows or ():
        if not isinstance(row, Mapping):
            raise TypeError("再平衡表格行必须是映射")
        display = dict(row)
        display["当前占比"] = f"{row['当前占比']:.1f}%"
        display["目标占比"] = f"{row['目标占比']:.1f}%"
        display["偏离"] = f"{row['偏离']:+.1f}%"
        amount = row["建议金额"]
        display["目标差额(元)"] = ("+" if amount > 0 else "") + f"{amount:,.0f}"
        display["算术方向"] = row["建议动作"]
        display.pop("建议金额", None)
        display.pop("建议动作", None)
        result.append(display)
    return result


def build_risk_budget_table_rows(categories: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Format category budget facts without deciding whether to rebalance."""
    status_labels = {"over": "🔴 超配", "ok": "🟢 达标", "under": "⚪ 欠配"}
    result = []
    for category in categories or ():
        if not isinstance(category, Mapping):
            raise TypeError("风险预算分类项必须是映射")
        status = str(category["status"])
        status_label = status_labels.get(status)
        if status_label is None:
            status_label = str(category.get("status_label") or status)
        result.append({
            "资产类别": str(category["category"]),
            "状态": status_label,
            "当前占比": f"{category['current_pct']:.1f}%",
            "目标占比": f"{category['target_pct']:.1f}%",
            "预算用量": f"{category['usage_pct']:.0f}%",
        })
    return result


def build_execution_checklist_rows(items: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Format execution arithmetic while preserving its non-transactional boundary."""
    result = []
    for item in items or ():
        if not isinstance(item, Mapping):
            raise TypeError("执行清单项必须是映射")
        fund_name = str(item["fund_name"])
        fund_code = str(item.get("fund_code") or "")
        result.append({
            "方向": str(item["direction"]),
            "基金": fund_name + (" (" + fund_code + ")" if fund_code else ""),
            "金额": f"{item['amount']:,.0f}",
            "分批": f"{item['batches']} 批 × {item['per_batch']:,.0f}",
            "占比变化": f"{item['current_weight']:.1f}% → {item['projected_weight']:.1f}%",
        })
    return result


def build_ai_portfolio_analysis(analysis: Mapping[str, Any]) -> dict[str, Any]:
    """Build facts-only AI input while stripping legacy recommendation actions."""
    if not isinstance(analysis, Mapping):
        raise TypeError("AI 组合分析输入必须是映射")
    suggestions = analysis.get("suggestions") or ()
    if not isinstance(suggestions, Sequence) or isinstance(suggestions, (str, bytes)):
        raise TypeError("AI 组合分析 suggestions 必须是序列")
    clean_suggestions = []
    for suggestion in suggestions:
        if not isinstance(suggestion, Mapping):
            raise TypeError("AI 组合分析建议项必须是映射")
        clean_suggestions.append({
            "type": suggestion.get("type"),
            "title": suggestion.get("title"),
            "detail": suggestion.get("detail"),
            "action": "",
        })
    return {
        "categories": analysis.get("categories"),
        "risk": analysis.get("risk"),
        "suggestions": clean_suggestions,
    }


def render_portfolio_structure_facts(
    allocation_loader: Callable[[], Mapping[str, Any]],
    analysis_loader: Callable[[], Mapping[str, Any] | None],
) -> Mapping[str, Any] | None:
    """Render allocation and structure facts while calculations stay injected."""
    if not callable(allocation_loader):
        raise TypeError("资产配置 loader 不可调用")
    if not callable(analysis_loader):
        raise TypeError("组合结构 loader 不可调用")

    st.markdown(
        '<div class="portfolio-section-title">'
        "<h3>资产配置</h3>"
        '<div class="portfolio-section-hint">按基金名称关键词粗分大类，仅观察用，可能分错。</div>'
        "</div>",
        unsafe_allow_html=True,
    )
    allocation = allocation_loader()
    if allocation:
        allocation_model = build_allocation_chart_model(allocation)
        figure = px.pie(
            values=allocation_model["values"],
            names=allocation_model["names"],
            color_discrete_sequence=list(ALLOCATION_COLORS),
        )
        figure.update_traces(textposition="inside", textinfo="percent+label")
        figure.update_layout(
            showlegend=True,
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            height=360,
            margin={"l": 10, "r": 10, "t": 10, "b": 10},
            font={"color": "#334155"},
        )
        st.plotly_chart(figure, use_container_width=True)

    st.markdown(
        '<div class="portfolio-section-title">'
        "<h3>组合结构事实</h3>"
        '<div class="portfolio-section-hint">只列占比与集中度数字，不给「该买谁」。</div>'
        "</div>",
        unsafe_allow_html=True,
    )
    analysis = analysis_loader()
    if not analysis:
        return analysis

    structure_model = build_portfolio_structure_html(analysis)
    st.markdown(structure_model["category_cards_html"], unsafe_allow_html=True)
    st.markdown(structure_model["risk_cards_html"], unsafe_allow_html=True)
    for suggestion in analysis.get("suggestions") or ():
        if not isinstance(suggestion, Mapping):
            raise TypeError("组合结构建议项必须是映射")
        detail = str(suggestion.get("detail") or "")
        title = str(suggestion.get("title") or "")
        if suggestion.get("type") == "warning":
            st.warning("**" + title + "**\n\n" + detail)
        else:
            st.caption("**" + title + "**：" + detail)
    return analysis


def render_rebalance_risk_facts(
    target_profiles: Mapping[str, Any],
    rebalance_builder: Callable[[str, float], Mapping[str, Any]],
    risk_budget_builder: Callable[[str], Mapping[str, Any]],
    configuration: Callable[[], Any],
) -> Mapping[str, Any]:
    """Render rebalance and budget facts while calculators and writes stay injected."""
    if not isinstance(target_profiles, Mapping):
        raise TypeError("目标组合配置必须是映射")
    profile_names = list(target_profiles.keys())
    if len(profile_names) < 2:
        raise ValueError("目标组合至少需要两个选项")
    if not callable(rebalance_builder):
        raise TypeError("再平衡计算器不可调用")
    if not callable(risk_budget_builder):
        raise TypeError("风险预算计算器不可调用")
    if not callable(configuration):
        raise TypeError("风险配置 handler 不可调用")

    st.markdown("### 再平衡测算（算术，非 AI 结论）")
    profile_col, amount_col = st.columns([1, 1])
    with profile_col:
        rebalance_profile = st.selectbox(
            "目标组合",
            profile_names,
            index=1,
            key="rebalance_profile",
        )
    with amount_col:
        min_trade_amount = st.number_input(
            "最小调整金额 (元)",
            min_value=100,
            value=500,
            step=100,
            key="rebalance_min_trade",
        )

    rebalance_plan = rebalance_builder(rebalance_profile, min_trade_amount)
    if not isinstance(rebalance_plan, Mapping):
        raise TypeError("再平衡计算结果必须是映射")
    st.caption(str(rebalance_plan["summary"]))
    rebalance_rows = build_rebalance_table_rows(rebalance_plan["rows"])
    if rebalance_rows:
        st.dataframe(pd.DataFrame(rebalance_rows), width="stretch", hide_index=True)
        st.info("正数=相对目标偏少，负数=相对目标偏多（算术事实）。是否调仓由远程 AI 判断，不会自动交易。")

    st.markdown("#### 组合风险预算")
    budget = risk_budget_builder(rebalance_profile)
    if not isinstance(budget, Mapping):
        raise TypeError("风险预算计算结果必须是映射")
    categories = budget.get("categories")
    over_funds = budget.get("over_funds")
    if not isinstance(categories, Sequence) or isinstance(categories, (str, bytes)):
        raise TypeError("风险预算 categories 必须是序列")
    if not isinstance(over_funds, Sequence) or isinstance(over_funds, (str, bytes)):
        raise TypeError("风险预算 over_funds 必须是序列")

    if any(category["status"] == "over" for category in categories) or over_funds:
        st.warning(str(budget["headline"]))
    else:
        st.success(str(budget["headline"]))
    budget_rows = build_risk_budget_table_rows(categories)
    st.dataframe(pd.DataFrame(budget_rows), width="stretch", hide_index=True)
    if over_funds:
        over_text_parts = []
        for fund in over_funds:
            if not isinstance(fund, Mapping):
                raise TypeError("风险预算超限基金项必须是映射")
            over_text_parts.append(f"{fund['name']} {fund['weight']:.1f}%")
        st.caption(
            f"⚠️ 单只超过 {budget['single_fund_cap']:.0f}% 上限："
            + "、".join(over_text_parts)
        )

    configuration()
    return rebalance_plan


def render_portfolio_followup_facts(handlers: Mapping[str, WorkspaceHandler]) -> None:
    """Render post-budget read-only tools while their data sources stay injected."""
    opportunity_radar = require_handler(handlers, "opportunity_radar")
    pre_action_checklist = require_handler(handlers, "pre_action_checklist")
    execution_checklist = require_handler(handlers, "execution_checklist")

    opportunity_radar()
    pre_action_checklist()

    st.markdown("#### 基金级执行清单")
    batches = st.selectbox(
        "分批执行",
        [1, 2, 3, 4],
        index=2,
        key="rebalance_batches",
        help="把每笔调整拆成几批执行，降低择时风险；默认分 3 批。",
    )
    checklist = execution_checklist(batches)
    if not isinstance(checklist, Mapping):
        raise TypeError("执行清单计算结果必须是映射")
    items = checklist.get("items")
    notes = checklist.get("notes")
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        raise TypeError("执行清单 items 必须是序列")
    if not isinstance(notes, Sequence) or isinstance(notes, (str, bytes)):
        raise TypeError("执行清单 notes 必须是序列")

    st.caption(str(checklist["summary"]))
    if items:
        rows = build_execution_checklist_rows(items)
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    for note in notes:
        st.caption("• " + str(note))
    st.caption("再平衡清单是按目标比例做的算术拆分，不是 AI 买卖结论；是否执行请结合上方 AI。")


def render_portfolio_ai_explanation(
    analysis: Mapping[str, Any],
    ai_explainer: Callable[[Mapping[str, Any]], Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    """Render optional remote-AI interpretation while provider access stays injected."""
    if not isinstance(analysis, Mapping):
        raise TypeError("AI 组合解读 analysis 必须是映射")
    if not callable(ai_explainer):
        raise TypeError("AI 组合解读 handler 不可调用")

    st.markdown("### AI 组合解读（可选）")
    st.caption("组合层面「该不该调、怎么调」再问一遍远程 AI；上面的占比数字只是事实材料。")
    if not st.button(
        "问 AI：我的组合结构有什么问题",
        type="primary",
        key="portfolio_ai_explanation",
    ):
        return None

    clean_analysis = build_ai_portfolio_analysis(analysis)
    with st.spinner("正在用远程 AI 解读组合结构..."):
        result = ai_explainer(clean_analysis)
    if not isinstance(result, Mapping):
        raise TypeError("AI 组合解读结果必须是映射")

    fallback_reason = result.get("fallback_reason")
    if result.get("source") == "ai_unavailable" or fallback_reason:
        message = "AI 未启用或调用失败，不展示本地规则替代结论。"
        if fallback_reason:
            message += " " + str(fallback_reason)
        st.warning(message)
        return result

    key_points = _require_ai_result_sequence(result, "key_points")
    risk_warnings = _require_ai_result_sequence(result, "risk_warnings")
    next_steps = _require_ai_result_sequence(result, "next_steps")
    st.info(str(result.get("summary") or ""))
    if result.get("provider"):
        st.caption("解读来源：" + str(result["provider"]) + "（远程 AI）")
    point_col, risk_col, step_col = st.columns(3)
    with point_col:
        st.markdown("**关键判断**")
        for point in key_points:
            st.write("- " + str(point))
    with risk_col:
        st.markdown("**风险提醒**")
        for warning in risk_warnings:
            st.write("- " + str(warning))
    with step_col:
        st.markdown("**可执行步骤**")
        for step in next_steps:
            st.write("- " + str(step))
    return result


def _require_ai_result_sequence(result: Mapping[str, Any], key: str) -> Sequence[Any]:
    value = result.get(key, ())
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise TypeError("AI 组合解读 " + key + " 必须是序列")
    return value


def render_portfolio_facts_workspace(
    handlers: Mapping[str, WorkspaceHandler],
    module_enabled: Callable[[str], bool],
) -> None:
    """Render the complete local-facts container around injected boundaries."""
    if not module_enabled("portfolio_local"):
        return

    conflict_banner = require_handler(handlers, "conflict_banner")
    capital_allocation = require_handler(handlers, "capital_allocation")
    content = require_handler(handlers, "content")
    configuration = require_handler(handlers, "configuration")

    render_section_header(
        "本地事实材料（默认折叠）",
        "资金分拆、再平衡、纪律线、预算都是本地算术/阈值；与 AI 冲突时只信上方 AI。",
        "DISCIPLINE",
    )
    with st.expander(
        "本地事实：资金配置算术 / 结构占比 / 再平衡 / 纪律线 / 预算（非买卖结论）",
        expanded=False,
    ):
        conflict_banner()
        capital_allocation()
        content(configuration)
