"""Reusable stateless layout components for the local Streamlit workstation."""

import html

import streamlit as st

PAGE_META = {
    "操作台": {
        "title": "今天",
        "subtitle": "先看今天最该做的一件事，再处理待确认事项。",
    },
    "我的组合": {
        "title": "我的组合",
        "subtitle": "查看资产、持仓与账本，需要时再维护数据。",
    },
    "基金研究": {
        "title": "基金研究",
        "subtitle": "分析单只基金，管理值得继续观察的候选。",
    },
    "工具箱": {
        "title": "复盘与提醒",
        "subtitle": "集中查看计划、提醒、决策历史与回测结果。",
    },
    "设置": {
        "title": "设置",
        "subtitle": "管理 AI、备份、通知和本机配置。",
    },
}


def _esc(value):
    return html.escape(str(value), quote=True)


def render_page_header(page):
    meta = PAGE_META.get(page, PAGE_META["操作台"])
    st.markdown(
        '<div class="app-header">'
        "<div>"
        '<div class="app-title">' + _esc(meta.get("title", page)) + "</div>"
        '<div class="app-subtitle">' + _esc(meta.get("subtitle", "")) + "</div>"
        "</div>"
        "</div>",
        unsafe_allow_html=True,
    )


def render_section_header(title, hint="", kicker=""):
    kicker_html = '<div class="section-kicker">' + _esc(kicker) + "</div>" if kicker else ""
    hint_html = '<div class="section-hint">' + _esc(hint) + "</div>" if hint else ""
    st.markdown(
        '<div class="section-header">'
        "<div>"
        + kicker_html
        + '<div class="section-title">' + _esc(title) + "</div>"
        + hint_html
        + "</div>"
        "</div>",
        unsafe_allow_html=True,
    )


def render_workflow_strip(steps):
    items = []
    for step in steps:
        items.append(
            '<div class="workflow-step">'
            '<span class="workflow-step-badge">' + _esc(step.get("badge", "")) + "</span>"
            '<div class="workflow-step-title">' + _esc(step.get("title", "")) + "</div>"
            '<div class="workflow-step-detail">' + _esc(step.get("detail", "")) + "</div>"
            "</div>"
        )
    st.markdown(
        '<div class="workflow-strip">' + "".join(items) + "</div>",
        unsafe_allow_html=True,
    )
