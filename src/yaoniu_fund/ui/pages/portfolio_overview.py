"""Read-only portfolio summary, AI holding guidance, and holding table UI."""

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from typing import Any

import pandas as pd
import streamlit as st

from ..components.layout import render_section_header
from ..presentation import esc, portfolio_signed_number, portfolio_tone

AI_HOLDING_TAG_STYLES = {
    "stop_loss": ("#b91c1c", "#fee2e2"),
    "take_profit": ("#c2410c", "#fff7ed"),
    "drawdown": ("#c2410c", "#ffedd5"),
    "add": ("#047857", "#ecfdf5"),
    "dca": ("#1d4ed8", "#eff6ff"),
    "buy_new": ("#6d28d9", "#f5f3ff"),
    "watch_candidate": ("#475569", "#f1f5f9"),
    "hold": ("#64748b", "#f8fafc"),
    "pending_ai": ("#92400e", "#fef3c7"),
    "paused": ("#92400e", "#fef3c7"),
    "pending": ("#64748b", "#f1f5f9"),
}


def build_portfolio_summary_html(portfolio_value: Mapping[str, Any]) -> str:
    """Build the six-card portfolio fact summary with China-market profit colors."""
    holdings = portfolio_value.get("holdings") or []
    profit = portfolio_value["total_profit"]
    pct = portfolio_value["total_profit_pct"]
    tone_class = portfolio_tone(profit)
    daily_profit = float(portfolio_value.get("daily_profit") or 0)
    daily_pct = float(portfolio_value.get("daily_profit_pct") or 0)
    daily_tone = portfolio_tone(daily_profit)
    return (
        '<div class="portfolio-summary-grid">'
        '<div class="portfolio-summary-card"><div class="portfolio-summary-label">总成本</div>'
        '<div class="portfolio-summary-value">' + f"{portfolio_value['total_cost']:,.0f}" + ' 元</div>'
        '<div class="portfolio-summary-note">投入本金估算</div></div>'
        '<div class="portfolio-summary-card"><div class="portfolio-summary-label">总市值</div>'
        '<div class="portfolio-summary-value">' + f"{portfolio_value['total_value']:,.0f}" + ' 元</div>'
        '<div class="portfolio-summary-note">按最新净值估算</div></div>'
        '<div class="portfolio-summary-card"><div class="portfolio-summary-label">总收益</div>'
        '<div class="portfolio-summary-value ' + tone_class + '">' + portfolio_signed_number(profit, 0) + ' 元</div>'
        '<div class="portfolio-summary-note">当前浮动收益</div></div>'
        '<div class="portfolio-summary-card"><div class="portfolio-summary-label">收益率</div>'
        '<div class="portfolio-summary-value ' + tone_class + '">' + portfolio_signed_number(pct, 2) + '%</div>'
        '<div class="portfolio-summary-note">相对成本</div></div>'
        '<div class="portfolio-summary-card"><div class="portfolio-summary-label">日收益</div>'
        '<div class="portfolio-summary-value ' + daily_tone + '">' + portfolio_signed_number(daily_profit, 0) + ' 元</div>'
        '<div class="portfolio-summary-note">最近净值日 ' + portfolio_signed_number(daily_pct, 2) + '%</div></div>'
        '<div class="portfolio-summary-card"><div class="portfolio-summary-label">持仓数量</div>'
        '<div class="portfolio-summary-value">' + str(len(holdings)) + ' 只</div>'
        '<div class="portfolio-summary-note">当前组合规模</div></div>'
        '</div>'
    )


def select_previous_snapshot(
    snapshots: Sequence[Mapping[str, Any]],
    today: date | datetime,
) -> Mapping[str, Any] | None:
    """Select the latest snapshot strictly before today, never today's overwrite."""
    today_s = today.strftime("%Y-%m-%d")
    older = [snapshot for snapshot in snapshots if str(snapshot.get("date")) < today_s]
    return older[-1] if older else None


def build_holdings_table_html(
    holdings: Sequence[Mapping[str, Any]],
    ai_tag_bundle: Mapping[str, Any],
) -> str:
    """Build the read-only holding table from ledger facts and remote-AI labels."""
    ai_tags = ai_tag_bundle.get("tags") or {}
    rows = ""
    for index, holding in enumerate(holdings, 1):
        item_profit = holding["profit"]
        item_pct = holding["profit_pct"]
        row_class = portfolio_tone(item_profit)
        daily_item_profit = float(holding.get("daily_profit") or 0)
        daily_item_pct = float(holding.get("daily_profit_pct") or 0)
        daily_class = portfolio_tone(daily_item_profit)

        code = str(holding.get("code") or "")
        tag = ai_tags.get(code)
        if ai_tag_bundle.get("status") == "disabled":
            tag_kind, tag_label = "paused", "AI未启用"
            tag_title = "请先在设置中启用远程 AI"
        elif ai_tag_bundle.get("status") in ("error", "paused") and not tag:
            tag_kind, tag_label = "pending", "AI暂停"
            tag_title = str(ai_tag_bundle.get("headline") or "等待 AI")
        elif tag:
            tag_kind = tag.get("kind") or "hold"
            tag_label = (tag.get("icon") or "") + " " + str(tag.get("label") or tag_kind)
            tag_title = str(tag.get("headline") or tag_label)
        else:
            tag_kind, tag_label = "pending_ai", "待 AI 判断"
            tag_title = "当前没有可验证的 AI 结论；本地未代填持有或买卖判断"
        text_color, background = AI_HOLDING_TAG_STYLES.get(tag_kind, AI_HOLDING_TAG_STYLES["pending"])

        rows += (
            '<tr>'
            '<td>' + str(index) + '</td>'
            '<td><span class="portfolio-code">' + esc(holding["code"]) + '</span></td>'
            '<td><span class="portfolio-fund-name">' + esc(holding["name"]) + '</span></td>'
            '<td style="text-align:right;">' + f"{holding['amount']:,.2f}" + '</td>'
            '<td class="' + row_class + '" style="text-align:right;font-weight:760;">'
            + portfolio_signed_number(item_profit, 2) + '</td>'
            '<td class="' + row_class + '" style="text-align:right;font-weight:760;">'
            + portfolio_signed_number(item_pct, 2) + '%</td>'
            '<td class="' + daily_class + '" style="text-align:right;font-weight:760;">'
            + portfolio_signed_number(daily_item_profit, 2) + '<br><span class="metric-note">'
            + portfolio_signed_number(daily_item_pct, 2) + '%</span></td>'
            '<td style="text-align:center;">'
            '<span class="portfolio-tag" style="background:' + background + ';color:' + text_color
            + ';" title="' + esc(tag_title) + '">' + esc(tag_label.strip()) + '</span></td>'
            '</tr>'
        )

    return (
        '<div class="portfolio-table-wrap">'
        '<table class="portfolio-table">'
        '<thead><tr>'
        '<th>序号</th>'
        '<th>基金代码</th>'
        '<th>基金名称</th>'
        '<th style="text-align:right;">持有金额</th>'
        '<th style="text-align:right;">持有收益</th>'
        '<th style="text-align:right;">收益率</th>'
        '<th style="text-align:right;">日收益</th>'
        '<th style="text-align:center;">AI结论</th>'
        '</tr></thead>'
        '<tbody>' + rows + '</tbody></table></div>'
    )


def render_portfolio_overview(
    portfolio_value: Mapping[str, Any],
    *,
    holding_advisor: Callable[[Sequence[Mapping[str, Any]], Mapping[str, Any]], Any],
    tag_loader: Callable[..., Mapping[str, Any]],
    snapshot_loader: Callable[[], Sequence[Mapping[str, Any]]],
    snapshot_diff_builder: Callable[[Sequence[Mapping[str, Any]], Mapping[str, Any] | None], Mapping[str, Any]],
    now: datetime | None = None,
) -> None:
    """Render portfolio facts and remote-AI guidance without owning money writes."""
    holdings = portfolio_value.get("holdings") or []
    render_section_header(
        "AI 持仓判断（主结论）",
        "先看继续持有、卖出、止盈、定投或补仓结论；本地评分与再平衡不参与定论。",
        "HOLDING DECISION",
    )
    st.info("避免矛盾：若下方本地事实与 AI 结论不一致，以 AI 结论为准。")
    tag_col1, tag_col2 = st.columns([3, 1])
    with tag_col2:
        force_ai_tags = st.button("重新问 AI", key="refresh_ai_holding_tags", type="secondary")
    with tag_col1:
        st.caption("结论列给出当前动作类型；需要追问原因时再展开下方持仓助理。")

    with st.spinner("正在用远程 AI 生成持仓结论标签…"):
        ai_tag_bundle = tag_loader(portfolio_value, force_refresh=force_ai_tags)
    if ai_tag_bundle.get("status") == "disabled":
        st.info("远程 AI 未启用：结论列显示“AI未启用”。请到设置页启用。")
    elif ai_tag_bundle.get("status") == "error":
        st.warning(ai_tag_bundle.get("headline") or "AI 结论生成失败")
    elif ai_tag_bundle.get("status") == "paused":
        st.warning(ai_tag_bundle.get("headline") or "AI 决策暂停")
    elif ai_tag_bundle.get("headline"):
        st.caption("AI 摘要：" + str(ai_tag_bundle.get("headline"))[:120])
    st.markdown(build_holdings_table_html(holdings, ai_tag_bundle), unsafe_allow_html=True)

    with st.expander("继续追问某只持仓", expanded=False):
        holding_advisor(holdings, portfolio_value)

    render_section_header(
        "资产总览",
        "组合成本、市值、收益和最近净值日变化属于账本事实。",
        "PORTFOLIO SNAPSHOT",
    )
    st.markdown(build_portfolio_summary_html(portfolio_value), unsafe_allow_html=True)

    try:
        snapshots = snapshot_loader()
        previous = select_previous_snapshot(snapshots, now or datetime.now())
        diff = snapshot_diff_builder(holdings, previous)
        if previous and diff.get("has_diff"):
            st.info(diff.get("headline") or "")
            with st.expander("与上次快照差异明细（账本核对）", expanded=False):
                if diff.get("added"):
                    st.caption("新增：" + "、".join(item["name"] for item in diff["added"][:8]))
                if diff.get("removed"):
                    st.caption("减少：" + "、".join(item["name"] for item in diff["removed"][:8]))
                if diff.get("changed"):
                    rows = [
                        {
                            "基金": change["name"],
                            "上次市值": change.get("prev_amount"),
                            "当前市值": change.get("amount"),
                            "差额": change.get("delta"),
                        }
                        for change in diff["changed"][:20]
                    ]
                    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        elif not previous:
            st.caption("尚无历史组合快照；用几天后会自动对比漏记的申购/赎回。")
    except Exception as exc:
        print(f"snapshot diff failed: {exc}")
