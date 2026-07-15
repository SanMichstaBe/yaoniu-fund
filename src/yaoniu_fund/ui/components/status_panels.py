"""Read-only decision status panels for the Streamlit workstation."""

import math

import pandas as pd
import streamlit as st

from yaoniu_fund.ui.presentation import (
    advisor_float,
    advisor_money,
    advisor_percent,
    esc,
    source_state,
)

ADVISOR_PRIORITY_LABELS = {"high": "高", "medium": "中", "low": "低"}


def _as_mapping(value):
    return value if isinstance(value, dict) else {}


def _as_mapping_rows(value):
    if not isinstance(value, (list, tuple)):
        return []
    return [row for row in value if isinstance(row, dict)]


def _as_text_items(value):
    if value in (None, ""):
        return []
    if isinstance(value, set):
        value = sorted(value, key=str)
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item)]
    return [str(value)]


def _safe_count(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(number):
        return 0
    return max(int(number), 0)


def _format_quality_score(value):
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number):
        return ""
    return str(int(number)) if number.is_integer() else f"{number:g}"


def _format_change_pct(value):
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{number:+.2f}%" if math.isfinite(number) else "—"


def render_session_desk(session, key_prefix="session", *, compact=False):
    """Render trading-clock facts and related intraday proxies."""
    session = _as_mapping(session)
    clock = _as_mapping(session.get("clock"))
    phase = str(clock.get("phase") or "")
    label = str(clock.get("label") or "会话")
    tip = str(clock.get("tip") or "")
    minutes = clock.get("minutes_to_cutoff")
    can_target_today = bool(clock.get("can_target_today_nav"))

    if phase in ("open", "near_close", "pre_open"):
        tone = "state-bullish" if phase != "near_close" else "risk-medium"
    elif phase == "after_close":
        tone = "state-bearish"
    else:
        tone = "risk-medium"

    minutes_text = (
        "距 15:00 约 " + str(minutes) + " 分钟"
        if minutes is not None and can_target_today
        else ""
    )
    st.markdown(
        '<div class="portfolio-section" style="margin:10px 0;">'
        '<div class="portfolio-section-title">'
        "<h3>盘中决策窗口</h3>"
        f'<span class="state-badge {tone}">{esc(label)}</span>'
        "</div>"
        f'<div style="font-weight:700;margin-bottom:6px;">{esc(minutes_text)}</div>'
        f'<div class="portfolio-section-hint">{esc(tip)}</div>'
        '<div class="metric-note" style="margin-top:8px;">'
        f'{esc("净值=已公布账本（常 T+1）；盘中=相关指数/ETF/美股代理，不是基金实时净值。")}'
        "</div></div>",
        unsafe_allow_html=True,
    )

    a_share = _as_mapping(session.get("a_share"))
    us_market = _as_mapping(session.get("us_market"))
    index_rows = _as_mapping_rows(a_share.get("indices"))
    etf_rows = _as_mapping_rows(a_share.get("etfs"))
    us_rows = _as_mapping_rows(us_market.get("items"))

    if index_rows or etf_rows or us_rows:
        column_count = min(4, max(1, len(index_rows) + len(etf_rows[:1]) + len(us_rows[:1])))
        columns = st.columns(column_count)
        index = 0
        for row in index_rows[:3]:
            with columns[index % len(columns)]:
                name = str(row.get("name") or row.get("code") or "指数")
                st.metric(
                    name,
                    _format_change_pct(row.get("chg_pct")),
                    help=f"最新 {row.get('last')} · 今开 {row.get('open')}",
                )
            index += 1
        for row in etf_rows[:2]:
            with columns[index % len(columns)]:
                name = str(row.get("name") or row.get("code") or "ETF") + "·代理"
                st.metric(name, _format_change_pct(row.get("chg_pct")))
            index += 1
            if index >= len(columns):
                break
        for row in us_rows[:2]:
            with columns[index % len(columns)]:
                name = str(row.get("name") or row.get("symbol") or "美股") + "·隔夜"
                st.metric(name, _format_change_pct(row.get("change_pct")))
            index += 1
            if index >= len(columns):
                break
        cache_bits = []
        if a_share.get("from_cache"):
            cache_bits.append("A股代理缓存")
        if us_market.get("from_cache"):
            cache_bits.append("美股缓存")
        fetched_at = a_share.get("fetched_at") or us_market.get("fetched_at") or session.get("as_of") or ""
        st.caption(
            "相关集刷新：A股约5分钟 · 美股约15分钟 · 仅持仓相关代理+大盘锚点，非全市场。"
            + ((" · " + "、".join(cache_bits)) if cache_bits else "")
            + ((" · 更新于 " + str(fetched_at)) if fetched_at else "")
        )
    else:
        st.caption(str(a_share.get("error") or us_market.get("note") or "盘中代理暂无数据，可点刷新重试。"))

    limitations = _as_text_items(session.get("limitations"))
    related_set = _as_mapping(session.get("related_set"))
    reasons = _as_text_items(related_set.get("reasons"))
    if compact:
        if limitations:
            st.caption("数据限制：" + "；".join(limitations[:4]))
        if reasons:
            st.caption("相关集：" + "；".join(reasons[:6]))
    else:
        with st.expander("数据口径与限制", expanded=False):
            for line in limitations:
                st.write("- " + line)
            if reasons:
                st.caption("相关集：" + "；".join(reasons[:6]))


def render_advisor_focus_summary(advisor, data_quality, scan_timed_out=False):
    """Render today's primary AI decision and read-only quality facts."""
    from yaoniu_fund.ui.ux_helpers import format_ai_meta, format_one_thing_line, nav_freshness_level

    advisor = _as_mapping(advisor)
    data_quality = _as_mapping(data_quality)
    actions = _as_mapping_rows(advisor.get("actions"))
    primary_action = advisor.get("primary_action")
    top_action = primary_action if isinstance(primary_action, dict) else (actions[0] if actions else None)
    counts = _as_mapping(advisor.get("counts"))
    quality_label = str(data_quality.get("label") or "中可信")
    quality_score = _format_quality_score(data_quality.get("score"))
    quality_text = quality_label + ((" " + quality_score + "/100") if quality_score else "")
    nav_text = str(advisor.get("nav_freshness") or "暂无净值日期")
    nav_level = nav_freshness_level(nav_text)
    cache_flag = "【今日缓存】" if advisor.get("from_cache") else "【实时请求】"
    pending_ai_count = _safe_count(counts.get("pending"))

    if top_action:
        one_thing = format_one_thing_line(top_action)
    elif pending_ai_count:
        if advisor.get("decision_source") == "ai":
            one_thing = f"AI 本次未覆盖 {pending_ai_count} 只持仓 · 请刷新决策或逐只追问"
        else:
            one_thing = f"AI 当前不可用，{pending_ai_count} 只持仓待判断 · 本地未生成投资结论"
    else:
        one_thing = "AI 今日没有要求处理的动作"

    action_meta = ""
    if top_action:
        priority = str(top_action.get("priority") or "")
        action_meta = (
            str(top_action.get("kind_label") or "")
            + " · "
            + ADVISOR_PRIORITY_LABELS.get(priority, priority)
        )
    pending_count = sum(_safe_count(counts.get(key)) for key in ("sell", "add", "dca", "buy", "watch"))
    hold_count = _safe_count(counts.get("hold"))
    scope_text = "持仓+观察列表" if hold_count or pending_count or pending_ai_count else "待录入持仓"
    meta = format_ai_meta(
        provider=advisor.get("provider"),
        model=advisor.get("model"),
        generated_at=advisor.get("generated_at"),
        from_cache=advisor.get("from_cache"),
    )
    meta = cache_flag + " " + str(meta)

    st.markdown(
        '<div class="ai-panel">'
        '<div class="ai-header">'
        "<div>"
        '<div class="ai-title">今日就这一件</div>'
        f'<div class="ai-summary" style="font-size:20px;line-height:1.45;">{esc(one_thing)}</div>'
        f'<div class="metric-note" style="margin-top:8px;">{esc(meta)}</div>'
        "</div>"
        f'<div style="text-align:right;"><span class="state-badge risk-medium">{esc(action_meta or "复盘")}</span>'
        f'<div class="metric-note">{esc(str(pending_count))} 项待处理 · {esc(str(pending_ai_count))} 只待 AI</div></div>'
        "</div>"
        '<div class="risk-grid">'
        f'<div class="risk-stat"><div class="risk-stat-label">数据可信度</div><div class="risk-stat-value">{esc(quality_text)}</div></div>'
        f'<div class="risk-stat"><div class="risk-stat-label">净值新鲜度</div><div class="risk-stat-value">{esc(nav_text)}</div></div>'
        f'<div class="risk-stat"><div class="risk-stat-label">决策范围</div><div class="risk-stat-value">{esc(scope_text)}</div></div>'
        "</div>"
        "</div>",
        unsafe_allow_html=True,
    )
    if nav_level == "bad":
        st.error("净值偏旧：" + nav_text + " 建议刷新数据后再做金额决策。")
    elif nav_level == "warn":
        st.warning("净值略旧：" + nav_text)
    elif nav_level == "unknown":
        st.caption("净值日期暂缺，决策时请降低仓位强度或先刷新。")
    if top_action:
        copy_bits = [
            str(one_thing),
            str(top_action.get("reason") or "")[:200],
            str(top_action.get("amount_text") or ""),
        ]
        st.code("\n".join(bit for bit in copy_bits if bit).strip(), language=None)
        st.caption("可复制上面这段到备忘录；本系统不自动下单。")


def build_data_transparency_rows(advisor, data_quality, context):
    """Build the read-only data-source table shown below the AI decision."""
    advisor = _as_mapping(advisor)
    data_quality = _as_mapping(data_quality)
    context = _as_mapping(context)
    nav_freshness = str(advisor.get("nav_freshness") or "")
    rows = [
        {
            "数据": "组合净值",
            "状态": "可用" if nav_freshness else "待积累",
            "说明": nav_freshness or "当前持仓缺少净值日期",
        },
        {
            "数据": "决策范围",
            "状态": "持仓",
            "说明": "仅持仓 + 你添加的观察基金；不自动扫描市场新基",
        },
    ]
    for label, key in (
        ("市场归因", "market_attribution"),
        ("估值热度", "valuation_heat"),
        ("新闻归因", "news_attribution"),
        ("资金流/财报", "fund_flow"),
    ):
        state, detail = source_state(context.get(key))
        rows.append({"数据": label, "状态": state, "说明": str(detail)[:80]})

    warnings = _as_text_items(data_quality.get("warnings"))
    if warnings:
        rows.append({
            "数据": "风险事实",
            "状态": str(data_quality.get("label") or "中可信"),
            "说明": "；".join(warnings[:3]),
        })
    missing = _as_text_items(data_quality.get("missing"))
    if missing:
        rows.append({"数据": "数据缺口", "状态": "缺失", "说明": "、".join(missing[:5])})
    return rows


def render_data_transparency_panel(
    advisor,
    data_quality,
    context,
    scan_timed_out=False,
    *,
    wrap=True,
):
    """Render data-source status without turning it into investment advice."""
    rows = build_data_transparency_rows(advisor, data_quality, context)
    def render_rows():
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        st.caption("这些状态只说明今日事实包的数据来源和降级情况；最终动作仍以远程 AI 决策为准。")

    if wrap:
        with st.expander("数据状态", expanded=False):
            render_rows()
    else:
        render_rows()


def build_execution_impact_summary(action, total_value, executed_amount=None):
    """Build a static before/after position-weight summary for display only."""
    action = _as_mapping(action)
    amount = advisor_float(executed_amount if executed_amount is not None else action.get("amount"))
    current_value = max(advisor_float(action.get("value")), 0.0)
    portfolio_total = max(advisor_float(total_value), 0.0)
    if amount <= 0:
        return None

    kind = str(action.get("kind") or "")
    is_reduction = kind in {"stop_loss", "take_profit", "drawdown", "sell", "reduce"}
    after_value = max(current_value - amount, 0.0) if is_reduction else current_value + amount
    denominator = portfolio_total if portfolio_total > 0 else after_value
    before_weight = current_value / denominator * 100 if denominator else 0.0
    after_weight = after_value / denominator * 100 if denominator else 0.0
    direction = "卖出后" if is_reduction else "买入后"
    return (
        "**执行前影响预览**："
        + "当前市值约 " + advisor_money(current_value)
        + "，本次金额 " + advisor_money(amount)
        + "；" + direction + "该基金约 " + advisor_money(after_value)
        + "，占当前组合约 " + advisor_percent(before_weight) + " → " + advisor_percent(after_weight)
        + "。"
    )


def render_execution_impact_preview(action, total_value, executed_amount=None):
    """Render a static impact preview without mutating portfolio data."""
    summary = build_execution_impact_summary(action, total_value, executed_amount=executed_amount)
    if summary is None:
        st.caption("执行影响：当前建议未给出金额，填写本次可投入资金或记录实际执行金额后再复盘占比变化。")
        return
    st.markdown(summary)
    st.caption("预览按当前持仓总市值静态估算，不计交易确认延迟、手续费、净值波动和现金留存。")


__all__ = [
    "ADVISOR_PRIORITY_LABELS",
    "build_data_transparency_rows",
    "build_execution_impact_summary",
    "render_advisor_focus_summary",
    "render_data_transparency_panel",
    "render_execution_impact_preview",
    "render_session_desk",
]
