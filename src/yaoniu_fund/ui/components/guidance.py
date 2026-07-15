"""Stateless decision guidance components for Streamlit pages."""

import streamlit as st

from yaoniu_fund.ui.presentation import ai_decision_status, esc


def render_local_conflict_banner():
    """Remind users that local calculations never override AI decisions."""
    st.warning(
        "以下若与上方 AI 结论不一致，**以 AI 结论为准**。"
        "本区只是账本、阈值与算术，不是第二套推荐。"
    )


def render_cold_start_guide(ai_enabled, has_holdings):
    """Render the minimal onboarding path until AI and holdings are ready."""
    if ai_enabled and has_holdings:
        return

    st.markdown("### 3 步上手")
    steps = [
        ("1", "启用远程 AI", "到「设置 → AI 设置」选 MiMo/DeepSeek/OpenAI 等并填 Key。", not ai_enabled),
        ("2", "录入 1～3 只持仓", "到「我的组合」用快速粘贴或导入校准；只需代码+市值+收益。", not has_holdings),
        ("3", "生成今日一件事", "回到“今天”页，系统会用远程 AI 给出最该处理的一件动作。", True),
    ]
    for badge, title, detail, active in steps:
        tone = "state-bearish" if active else "state-bullish"
        st.markdown(
            f'<div class="guide-panel" style="margin:8px 0;padding:12px;">'
            f'<span class="state-badge {tone}">{badge}</span> '
            f'<b>{esc(title)}</b><div class="metric-note">{esc(detail)}</div></div>',
            unsafe_allow_html=True,
        )


def render_ai_decision_status(config):
    """Render the current remote-AI availability without local fallback advice."""
    status = ai_decision_status(config)
    tone = "positive" if status["enabled"] else "negative"
    state_tone = "state-bullish" if status["enabled"] else "state-bearish"
    st.markdown(
        '<div class="portfolio-section" style="margin-top:10px;">'
        '<div class="portfolio-section-title">'
        "<h3>AI 决策状态</h3>"
        f'<span class="state-badge {state_tone}">{esc(status["label"])}</span>'
        "</div>"
        f'<div class="{tone}" style="font-weight:760;margin-bottom:6px;">'
        f'{esc(status["summary"])}</div>'
        f'<div class="portfolio-section-hint">{esc(status["next_step"])}</div>'
        "</div>",
        unsafe_allow_html=True,
    )


def render_beginner_decision_steps(has_holdings, has_invest_amount, ai_enabled):
    """Render the three read-only readiness steps for today's decision."""
    steps = [
        ("1", "导入或确认持仓", "已有持仓" if has_holdings else "还没有持仓，AI 会先从候选观察开始"),
        ("2", "确认本次可投入资金", "已填写金额" if has_invest_amount else "未填写金额时只给方向，不生成买入/加仓金额"),
        ("3", "让 AI 给今日判断", "AI 已启用" if ai_enabled else "AI 未启用时暂停，不生成买卖结论"),
    ]
    html_steps = ""
    for number, title, detail in steps:
        html_steps += (
            '<div class="guide-step">'
            f'<div class="guide-step-num">{esc(number)}</div>'
            f'<div class="guide-step-title">{esc(title)}</div>'
            f'<div class="guide-step-detail">{esc(detail)}</div>'
            "</div>"
        )
    st.markdown(
        '<div class="guide-panel" style="margin:12px 0 16px;">'
        '<div class="guide-hero"><div class="guide-title">新手今日流程</div>'
        '<div class="guide-intro">不用手动挑一堆参数，按这三步让系统把事实交给 AI 判断。</div></div>'
        f'<div class="guide-grid">{html_steps}</div>'
        "</div>",
        unsafe_allow_html=True,
    )


__all__ = [
    "render_ai_decision_status",
    "render_beginner_decision_steps",
    "render_cold_start_guide",
    "render_local_conflict_banner",
]
