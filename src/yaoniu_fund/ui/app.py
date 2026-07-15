"""
要牛基金智能分析系统 - 最终版
"""

import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
from datetime import datetime, timedelta
from pathlib import Path
import io
import hashlib
import os
import re
import akshare as ak
from yaoniu_fund.application.analysis_history import AnalysisHistoryManager
from yaoniu_fund.infrastructure.storage.paths import PROJECT_ROOT
from yaoniu_fund.infrastructure.runtime.timeout import run_daemon_timeout
from yaoniu_fund.ui.components.layout import render_page_header, render_section_header
from yaoniu_fund.ui.components.guidance import (
    render_ai_decision_status,
    render_beginner_decision_steps,
    render_cold_start_guide,
    render_local_conflict_banner,
)
from yaoniu_fund.ui.components.feedback import queue_flash, render_queued_flash
from yaoniu_fund.ui.components.status_panels import (
    ADVISOR_PRIORITY_LABELS as _ADVISOR_PRIORITY_CN,
    render_advisor_focus_summary,
    render_data_transparency_panel,
    render_execution_impact_preview,
    render_session_desk,
)
from yaoniu_fund.ui.page_shell import (
    build_navigation_options,
    dispatch_page,
    navigation_page_label,
    resolve_navigation_page,
)
from yaoniu_fund.ui.pages.console import render_console_workspace
from yaoniu_fund.ui.pages.portfolio_dca import (
    build_dca_event_history_row as _build_dca_event_history_row,
    build_dca_history_row as _build_dca_history_row,
    build_dca_plan_save_feedback,
    build_dca_history_view,
    is_confirmed_dca_record as _is_confirmed_dca_record,
    render_dca_history,
    summarize_dca_events as _summarize_dca_events,
    summarize_dca_records as _summarize_dca_records,
)
from yaoniu_fund.ui.pages.portfolio import render_portfolio_workspace
from yaoniu_fund.ui.pages.portfolio_facts import (
    render_portfolio_ai_explanation,
    render_portfolio_facts_workspace,
    render_portfolio_followup_facts,
    render_portfolio_structure_facts,
    render_rebalance_risk_facts,
)
from yaoniu_fund.ui.pages.portfolio_management import (
    PortfolioActionResult,
    render_portfolio_management,
)
from yaoniu_fund.ui.pages.portfolio_overview import render_portfolio_overview
from yaoniu_fund.ui.pages.workspaces import (
    RESEARCH_TARGET_TAB_KEY,
    SETTINGS_TARGET_TAB_KEY,
    TOOLS_TARGET_TAB_KEY,
    render_research_workspace,
    render_settings_workspace,
    render_tools_workspace,
)
from yaoniu_fund.ui.presentation import (
    _advisor_float,
    _advisor_money,
    _advisor_percent,
    _confidence_badge_text,
    _resolve_executed_amount,
    _source_state,
    ai_decision_status,
    build_decision_history_rows,
    esc,
    format_history_percent,
    normalize_alerts_for_display,
    parse_upgrade_notes,
    portfolio_signed_number,
    portfolio_tone,
    signal_meta,
)
from yaoniu_fund.ui.theme import APP_CSS, render_app_theme

YAONIU_IMPORT_ONLY = os.environ.get("YAONIU_IMPORT_ONLY") == "1"

if not YAONIU_IMPORT_ONLY:
    st.set_page_config(
        page_title="要牛基金智能分析系统",
        page_icon=" ",
        layout="wide",
        initial_sidebar_state="expanded"
    )
    from streamlit import config as streamlit_config
    from yaoniu_fund.infrastructure.runtime.security import is_loopback_address

    _bind_address = streamlit_config.get_option("server.address")
    if not is_loopback_address(_bind_address):
        st.error(
            "安全保护：当前服务未绑定本机回环地址，页面已停止加载。"
            "请使用 --server.address 127.0.0.1 重新启动。"
        )
        st.stop()

# 使用缓存资源，只初始化一次
@st.cache_resource
def load_analyzers():
    from yaoniu_fund.application.analysis.enhanced_analyzer import EnhancedAnalyzer
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    from yaoniu_fund.application.analysis.fund_signal_analyzer import FundSignalAnalyzer
    from yaoniu_fund.domain.analysis.fund_analyzer import FundAnalyzer, PortfolioAnalyzer
    from yaoniu_fund.domain.portfolio_risk_manager import PortfolioRiskManager

    ea = EnhancedAnalyzer()
    pm = PortfolioManager()
    fa = FundAnalyzer()
    pa = PortfolioAnalyzer()
    fsa = FundSignalAnalyzer(fund_analyzer=fa, market_analyzer=ea.tech_analyzer)
    prm = PortfolioRiskManager(fund_analyzer=fa)

    # 启动兜底：不依赖后台调度也能定期清理 30 天前的旧提醒（cache_resource 每进程仅执行一次）
    try:
        from yaoniu_fund.application.scheduler import NotificationManager
        NotificationManager().clear_old(30)
    except Exception:
        pass

    return ea, pm, fa, pa, fsa, prm

if YAONIU_IMPORT_ONLY:
    enhanced_analyzer = None
    portfolio_manager = None
    fund_analyzer = None
    portfolio_analyzer = None
    fund_signal_analyzer = None
    portfolio_risk_manager = None
else:
    enhanced_analyzer, portfolio_manager, fund_analyzer, portfolio_analyzer, fund_signal_analyzer, portfolio_risk_manager = load_analyzers()


@st.cache_data(ttl=3600, show_spinner=False)
def cached_fund_analysis(code):
    result = fund_analyzer.analyze(str(code).strip())
    if result is None:
        raise ValueError("基金分析暂不可用")
    return result


@st.cache_resource
def load_analysis_history():
    return AnalysisHistoryManager()


analysis_history = None if YAONIU_IMPORT_ONLY else load_analysis_history()

ADVICE_STYLE_OPTIONS = ["保守", "平衡", "激进"]
ADVICE_STYLE_DESCRIPTIONS = {
    "保守": "交给 AI：少动、仓位偏小、止盈可更积极分批；事实不足时宁持有/观察。",
    "平衡": "交给 AI：默认节奏，分批为主；既不过度空仓，也不轻易重仓追入。",
    "激进": "交给 AI：仅在事实支持行动时提高金额/节奏；绝不能把观察硬改成买入。",
}


def normalize_advice_style(value):
    text = str(value or "平衡").strip()
    aliases = {"稳健": "保守", "谨慎": "保守", "默认": "平衡", "进取": "激进"}
    text = aliases.get(text, text)
    return text if text in ADVICE_STYLE_OPTIONS else "平衡"


def get_current_advice_style():
    return normalize_advice_style(st.session_state.get("global_advice_style", "平衡"))


IMPORT_COLUMN_ALIASES = {
    "code": ["基金代码", "代码", "fund_code", "code", "证券代码"],
    "name": ["基金名称", "名称", "fund_name", "name", "产品名称", "证券名称"],
    "amount": ["持有金额", "持有市值", "当前市值", "市值", "金额", "资产", "amount", "market_value"],
    "profit": ["持有收益", "累计收益", "收益", "盈亏", "持仓收益", "profit", "pnl"],
}


def normalize_import_code(value):
    text = str(value or "").strip()
    if not text or text.lower() == "nan":
        return ""
    if re.match(r"^\d+\.0$", text):
        text = text.split(".")[0]
    text = re.sub(r"\D", "", text)
    if text and len(text) < 6:
        text = text.zfill(6)
    return text


def parse_import_money(value):
    text = str(value or "").strip()
    if not text or text.lower() == "nan":
        return 0.0
    text = text.replace(",", "").replace("，", "")
    text = text.replace("￥", "").replace("¥", "").replace("元", "")
    text = text.replace(" ", "")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return float(text)
    except ValueError:
        return 0.0


def _find_import_column(columns, aliases):
    normalized = {str(col).strip().lower(): col for col in columns}
    for alias in aliases:
        key = alias.lower()
        if key in normalized:
            return normalized[key]
    for col in columns:
        text = str(col).strip().lower()
        if any(alias.lower() in text for alias in aliases):
            return col
    return None


def extract_holding_import_rows(df):
    if df is None or df.empty:
        return [], ["导入文件为空"]

    code_col = _find_import_column(df.columns, IMPORT_COLUMN_ALIASES["code"])
    amount_col = _find_import_column(df.columns, IMPORT_COLUMN_ALIASES["amount"])
    profit_col = _find_import_column(df.columns, IMPORT_COLUMN_ALIASES["profit"])
    name_col = _find_import_column(df.columns, IMPORT_COLUMN_ALIASES["name"])
    errors = []
    if code_col is None:
        errors.append("未找到基金代码列")
    if amount_col is None:
        errors.append("未找到持有金额/市值列")
    if profit_col is None:
        errors.append("未找到持有收益/盈亏列")
    if errors:
        return [], errors

    rows = []
    for _, row in df.iterrows():
        code = normalize_import_code(row.get(code_col))
        if not code:
            continue
        rows.append({
            "code": code,
            "name": str(row.get(name_col, "") or "").strip() if name_col is not None else "",
            "amount": round(parse_import_money(row.get(amount_col)), 2),
            "profit": round(parse_import_money(row.get(profit_col)), 2),
            "source": "holding_import",
        })
    if not rows:
        errors.append("没有识别到有效持仓行")
    return rows, errors


def read_holding_import_file(uploaded_file):
    name = getattr(uploaded_file, "name", "")
    data = uploaded_file.getvalue()
    lower_name = name.lower()
    if lower_name.endswith((".xlsx", ".xls")):
        try:
            return pd.read_excel(io.BytesIO(data))
        except ImportError as exc:
            raise ValueError("读取 Excel 需要 openpyxl，可先另存为 CSV 后导入。") from exc
    for encoding in ["utf-8-sig", "gbk", "gb18030"]:
        try:
            return pd.read_csv(io.BytesIO(data), encoding=encoding)
        except UnicodeDecodeError:
            continue
    return pd.read_csv(io.BytesIO(data))


@st.cache_data(ttl=300, show_spinner=False)
def load_upgrade_notes(limit=3):
    path = PROJECT_ROOT / "docs" / "版本升级说明.md"
    try:
        return parse_upgrade_notes(path.read_text(encoding="utf-8"), limit=limit)
    except Exception:
        return []

# 启动自动定时任务（每天15:30自动更新数据+发送邮件）
from yaoniu_fund.application.scheduler import get_scheduler

@st.cache_resource
def load_scheduler():
    sched = get_scheduler()
    sched.start()
    return sched

scheduler = None if YAONIU_IMPORT_ONLY else load_scheduler()

CSS = APP_CSS
if not YAONIU_IMPORT_ONLY:
    render_app_theme()


def run_with_timeout(fn, timeout_seconds=8):
    """Return (result, timed_out) without blocking the page forever."""
    result, error = run_daemon_timeout(fn, timeout_seconds)
    if error == "请求超时":
        return None, True
    if error:
        return None, False
    return result, False


def render_due_reviews_and_winrate():
    """Personal 7-day follow-ups: then AI / you / now PnL + simple win-rate."""
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    from yaoniu_fund.domain.decision_review import build_decision_review
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager
    from yaoniu_fund.ui.ux_helpers import enrich_due_review_row, list_due_review_records, summarize_win_rate

    records = DecisionActionHistoryManager().list_records()
    due = list_due_review_records(records)
    try:
        pv = portfolio_manager.calculate_portfolio_value()
    except Exception:
        pv = {}
    holding_by_code = {
        str(h.get("code") or "").strip(): h
        for h in (pv.get("holdings") or [])
        if str(h.get("code") or "").strip()
    }
    snapshots = PortfolioSnapshotManager().list_snapshots()
    review = build_decision_review(records, portfolio_value=pv, snapshots=snapshots)
    win = summarize_win_rate(review.get("summary"))

    if due:
        st.warning(
            f"有 {len(due)} 条「7天后复盘」已到期：对照「当时 AI / 你的处理 / 现在收益」自行决定是否再问 AI。"
        )
        preview = []
        for r in due[:8]:
            code = str(r.get("fund_code") or "").strip()
            preview.append(enrich_due_review_row(r, holding_by_code.get(code)))
        st.dataframe(pd.DataFrame(preview), width="stretch", hide_index=True)
        st.caption("个人复盘表：不自动改建议，只帮你回忆。需要新结论请到下方决策单或基金研究再问 AI。")
    st.caption(win.get("headline") or "")


def render_backup_reminder():
    """Weekly personal backup nudge on console."""
    from pathlib import Path

    from yaoniu_fund.infrastructure.storage.paths import DATA_DIR
    from yaoniu_fund.ui.ux_helpers import backup_reminder_status

    latest_mtime = None
    candidates = []
    for folder in (DATA_DIR / "local_backups", Path(".")):
        p = Path(folder)
        if not p.is_dir():
            continue
        candidates.extend(p.glob("*backup*.zip"))
        candidates.extend(p.glob("yaoniu*.zip"))
    if candidates:
        newest = max(candidates, key=lambda x: x.stat().st_mtime)
        latest_mtime = datetime.fromtimestamp(newest.stat().st_mtime)

    status = backup_reminder_status(latest_mtime)
    if status.get("needed"):
        st.info(status.get("headline") + " 路径：设置 → 备份与恢复。")
    else:
        st.caption("备份：" + status.get("headline"))


def portfolio_display_action(base_action, holding, portfolio_value, advice_style="平衡"):
    """Deprecated: local operation labels are not shown in UI. Always defer to AI."""
    return ""


def _holdings_ai_fingerprint(holdings, advice_style="平衡"):
    """UI-level fingerprint for portfolio AI tags.

    Must include calendar day so yesterday's labels never stick across midnight
    in a long-lived Streamlit session. Position size / profit / style still primary.
    (Intraday market moves are handled by decide_daily's own session_fp cache key
    once this layer allows a re-call.)
    """
    from datetime import date as _date
    rows = []
    for h in holdings or []:
        rows.append((
            str(h.get("code") or ""),
            round(float(h.get("amount") or 0), 2),
            round(float(h.get("profit_pct") or 0), 2),
            str(h.get("nav_date") or "")[:10],
            bool((h.get("dca_plan") or {}).get("enabled")),
        ))
    rows.sort()
    return repr((rows, str(advice_style or "平衡"), _date.today().isoformat()))


def load_ai_holding_tags(portfolio_value, force_refresh=False):
    """Map fund code -> {label, kind, headline, priority} from remote AI daily decision.

    Uses the same build_daily_advisor path as the console (AI-only). Cached in
    session_state so opening 我的组合 does not spam the API every rerun.
    """
    from yaoniu_fund.infrastructure.providers.ai_provider import AIConfigManager
    from yaoniu_fund.application.investment_advisor import build_daily_advisor
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager
    from yaoniu_fund.domain.risk_budget import RiskBudgetManager, build_budget_check

    portfolio_value = portfolio_value or {}
    holdings = portfolio_value.get("holdings") or []
    advice_style = get_current_advice_style()
    fingerprint = _holdings_ai_fingerprint(holdings, advice_style)
    cache_key = "ai_holding_tags_cache"
    cached = st.session_state.get(cache_key) or {}
    if (
        not force_refresh
        and cached.get("fingerprint") == fingerprint
        and isinstance(cached.get("tags"), dict)
    ):
        return cached

    ai_config = AIConfigManager().load()
    status = ai_decision_status(ai_config)
    if not status.get("enabled"):
        result = {
            "fingerprint": fingerprint,
            "decision_source": "ai_unavailable",
            "headline": status.get("summary") or "远程 AI 未启用",
            "tags": {},
            "status": "disabled",
        }
        st.session_state[cache_key] = result
        return result

    try:
        snapshots = PortfolioSnapshotManager().list_snapshots()
    except Exception:
        snapshots = []
    try:
        market_sentiment = enhanced_analyzer.tech_analyzer.get_market_sentiment()
        market_valuation = enhanced_analyzer.tech_analyzer.get_valuation_percentile()
        market = {
            "sentiment_score": market_sentiment.get("score", 0),
            "sentiment_level": market_sentiment.get("level", ""),
            "valuation_percentile": market_valuation.get("pe_percentile", 0),
            "valuation_level": market_valuation.get("level", ""),
        }
    except Exception:
        market = None

    total = portfolio_value.get("total_value", 0)
    risk_manager = RiskBudgetManager()
    breaches = build_budget_check(holdings, total, manager=risk_manager) if holdings else []

    try:
        advisor = build_daily_advisor(
            portfolio_value,
            snapshots=snapshots,
            advice_style=advice_style,
            risk_manager=risk_manager,
            invest_amount=0.0,
            analyze_fn=cached_fund_analysis,
            market=market,
            budget_breaches=breaches,
            ai_config=ai_config,
            top_buy=5,
            advisor_context={"data_quality": build_current_decision_quality(portfolio_value=portfolio_value)},
        )
    except Exception as exc:
        result = {
            "fingerprint": fingerprint,
            "decision_source": "ai_unavailable",
            "headline": "AI 调用失败：" + str(exc)[:80],
            "tags": {},
            "status": "error",
        }
        st.session_state[cache_key] = result
        return result

    tags = {}
    for item in list(advisor.get("actions") or []) + list(advisor.get("holds") or []):
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        # Prefer non-hold actions if both exist for same code.
        prev = tags.get(code)
        if prev and prev.get("kind") != "hold" and item.get("kind") == "hold":
            continue
        tags[code] = {
            "kind": item.get("kind") or "hold",
            "label": item.get("kind_label") or item.get("kind") or "AI结论",
            "headline": str(item.get("headline") or "")[:48],
            "priority": item.get("priority") or "low",
            "icon": item.get("icon") or "",
        }

    result = {
        "fingerprint": fingerprint,
        "decision_source": advisor.get("decision_source") or "ai",
        "headline": advisor.get("headline") or "",
        "tags": tags,
        "status": "ok" if advisor.get("decision_source") == "ai" else "paused",
    }
    st.session_state[cache_key] = result
    return result


def render_holding_decision_advice(advice):
    """渲染 AI 持仓决策助理回答（三行结论优先）。"""
    if not advice:
        return

    from yaoniu_fund.ui.ux_helpers import format_ai_meta, three_line_conclusion

    tone = advice.get("tone", "neutral")
    tone_meta = {
        "positive": ("偏积极", "risk-low"),
        "neutral": ("观察", "risk-medium"),
        "caution": ("谨慎", "risk-high"),
    }
    tone_label, tone_class = tone_meta.get(tone, ("观察", "risk-medium"))
    lines = three_line_conclusion(advice)
    reasons = "".join("<li>" + esc(item) + "</li>" for item in advice.get("reasons", []))
    action_plan = "".join("<li>" + esc(item) + "</li>" for item in advice.get("action_plan", []))
    risk_warnings = "".join("<li>" + esc(item) + "</li>" for item in advice.get("risk_warnings", []))
    data_quality = advice.get("data_quality") or {}
    dq_bits = []
    if data_quality.get("summary"):
        dq_bits.append(esc(data_quality.get("summary")))
    if data_quality.get("warnings"):
        dq_bits.append("提醒：" + esc("；".join(data_quality.get("warnings", [])[:3])))
    if data_quality.get("missing"):
        dq_bits.append("缺口：" + esc("、".join(data_quality.get("missing", [])[:4])))
    data_quality_html = ""
    if data_quality:
        data_quality_html = (
            '<div class="ai-disclaimer"><b>数据可信度：'
            + esc(data_quality.get("label", "中可信"))
            + '</b> '
            + esc(str(data_quality.get("score", "")))
            + ("/100" if data_quality.get("score") is not None else "")
            + ("；" + "<br>".join(dq_bits) if dq_bits else "")
            + '</div>'
        )
    source = advice.get("provider", "远程 AI")
    advice_style = advice.get("advice_style") or get_current_advice_style()
    fallback_reason = advice.get("fallback_reason")
    fallback_html = ""
    if fallback_reason:
        fallback_html = '<div class="ai-disclaimer">远程 AI 暂不可用，已暂停 AI 决策：' + esc(fallback_reason) + '</div>'
    meta = format_ai_meta(
        provider=source,
        model=advice.get("model"),
        generated_at=advice.get("generated_at"),
        from_cache=advice.get("from_cache"),
    )

    st.markdown(
        '<div class="ai-panel">'
        '<div class="ai-header">'
        '<div>'
        '<div class="ai-title">' + esc(advice.get("title", "AI 持仓决策助理")) + '</div>'
        '<div class="metric-note">' + esc(meta) + ' · 风格 ' + esc(advice_style) + '</div>'
        '</div>'
        '<div style="text-align:right;"><span class="state-badge ' + tone_class + '">' + esc(tone_label) + '</span></div>'
        '</div>'
        '<div class="decision-action">' + esc(lines["buy_or_not"]) + '</div>'
        '<div class="insight-kv" style="margin-top:10px;"><div class="insight-label">1 结论</div>'
        '<div class="insight-value">' + esc(lines["buy_or_not"]) + '</div></div>'
        '<div class="insight-kv"><div class="insight-label">2 节奏</div>'
        '<div class="insight-value">' + esc(lines["rhythm"]) + '</div></div>'
        '<div class="insight-kv"><div class="insight-label">3 风险</div>'
        '<div class="insight-value">' + esc(lines["risk"]) + '</div></div>'
        '<div class="ai-summary" style="margin-top:12px;">' + esc(advice.get("summary", "")) + '</div>'
        + fallback_html +
        '<div class="ai-disclaimer">' + esc(advice.get("disclaimer", "")) + '</div>'
        '</div>',
        unsafe_allow_html=True,
    )
    with st.expander("详细依据与方案（可展开）", expanded=False):
        st.markdown("**判断依据**")
        for item in advice.get("reasons", []) or []:
            st.write("- " + str(item))
        st.markdown("**操作方案**")
        for item in advice.get("action_plan", []) or []:
            st.write("- " + str(item))
        st.markdown("**风险提醒**")
        for item in advice.get("risk_warnings", []) or []:
            st.write("- " + str(item))
        if advice.get("data_scope"):
            st.caption("数据边界：" + str(advice.get("data_scope")))
        if data_quality_html:
            st.markdown(data_quality_html, unsafe_allow_html=True)
        # keep unused vars referenced for linter-less env
        _ = (reasons, action_plan, risk_warnings)


def render_decision_plan_save(payload, key_prefix):
    """Render a save action for the latest AI decision advice."""
    if not payload:
        return
    advice = payload.get("advice") or {}
    holding_context = payload.get("holding_context") or {}
    question = payload.get("question", "")
    holding = holding_context.get("holding") or {}
    code = str(holding.get("code", "")).strip()
    if not code:
        return

    st.caption("可以把这次 AI 建议保存为跟踪计划，后续由系统按收益率、回撤或仓位条件提醒你复盘。")
    if st.button("保存为 AI 跟踪计划", type="secondary", key=key_prefix + "_save_decision_plan"):
        from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager, PLAN_TYPE_LABELS

        plan = DecisionPlanManager().add_plan_from_advice(advice, holding_context, question)
        if plan:
            st.success("已保存为 " + PLAN_TYPE_LABELS.get(plan.get("plan_type"), "AI计划") + "：" + plan.get("fund_name", code))
            st.session_state.pop(key_prefix + "_decision_plan_payload", None)
        else:
            st.warning("未能保存计划，请确认基金代码和持仓上下文是否完整。")


def render_market_attribution(attribution):
    if not attribution:
        return
    indices = attribution.get("relevant_indices", [])[:3]
    holding_attr = attribution.get("holding_attribution") or {}
    chips = []
    for item in indices:
        if not item.get("available"):
            continue
        change = float(item.get("change_5d_pct") or 0)
        tone = "positive" if change >= 0 else "negative"
        sign = "+" if change >= 0 else ""
        chips.append(
            '<span class="state-badge ' + tone + '">' + esc(item.get("name", "")) + " 5日 " + sign + esc(change) + "%</span>"
        )
    chip_html = " ".join(chips)
    holding_chips = []
    for item in (holding_attr.get("top_industries") or [])[:3]:
        holding_chips.append(
            '<span class="state-badge neutral">' + esc(item.get("industry", "")) + " " + esc(item.get("pct", 0)) + "%</span>"
        )
    if holding_attr.get("top10_pct"):
        holding_chips.append('<span class="state-badge neutral">前10重仓 ' + esc(holding_attr.get("top10_pct", 0)) + "%</span>")
    holding_html = " ".join(holding_chips)
    st.markdown(
        '<div class="ai-disclaimer">'
        '<b>涨跌归因：</b>' + esc(attribution.get("summary", ""))
        + ('<div style="margin-top:8px;">' + chip_html + '</div>' if chip_html else '')
        + ('<div style="margin-top:8px;">' + holding_html + '</div>' if holding_html else '')
        + '</div>',
        unsafe_allow_html=True,
    )


def render_news_attribution(news_attribution):
    if not news_attribution:
        return
    items = news_attribution.get("items", []) or []
    meta = "缓存" if news_attribution.get("from_cache") else "联网"
    if not items:
        st.info(news_attribution.get("summary", "暂未找到高相关新闻事件。"))
        return
    direction_dot = {"利好": "📈 利好", "利空": "📉 利空", "中性": "➖ 中性"}
    earnings_dot = {"positive": "📊📈", "negative": "📊📉", "neutral": "📊"}
    tagged = (news_attribution.get("direction_tagged") or {}).get("tagged")
    shown = items[:5]
    has_earnings = any(item.get("is_earnings") for item in shown)
    rows = []
    for item in shown:
        reason_text = "；".join(str(reason) for reason in (item.get("reasons", []) or [])[:3])
        title = str(item.get("title", ""))
        url = str(item.get("url", ""))
        if url:
            title = "[" + title + "](" + url + ")"
        row = {
            "新闻": title,
            "时间": item.get("published_at", ""),
            "来源": item.get("source", "") or item.get("source_type", ""),
            "相关原因": reason_text,
            "相关分": round(float(item.get("score", 0) or 0), 1),
        }
        if has_earnings:
            row = {
                "财报": (earnings_dot.get(item.get("earnings_polarity"), "📊") + " " + str(item.get("earnings_signal", ""))) if item.get("is_earnings") else "",
                **row,
            }
        if tagged:
            row = {
                "方向": direction_dot.get(item.get("direction", ""), ""),
                "影响行业": "、".join(item.get("impact_industries", []) or []),
                **row,
            }
        rows.append(row)
    st.markdown("**相关新闻事件线索（" + meta + "）**")
    if has_earnings:
        earnings_count = sum(1 for item in shown if item.get("is_earnings"))
        st.caption("📊 本期发现 " + str(earnings_count) + " 条财报/业绩相关事件，已优先置顶。")
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    direction_meta = news_attribution.get("direction_tagged") or {}
    if not direction_meta.get("tagged") and direction_meta.get("fallback_reason"):
        st.caption("利好/利空判断未生效：" + direction_meta["fallback_reason"])
    st.caption(news_attribution.get("data_scope", "新闻只作为可能相关线索，不代表确认涨跌原因。"))


def build_current_review_workflow():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
    from yaoniu_fund.domain.portfolio_rebalancer import build_rebalance_plan
    from yaoniu_fund.application.review_workflow import (
        ReviewWorkflowManager,
        build_review_workflow,
    )
    from yaoniu_fund.application.scheduler import NotificationManager

    portfolio_value = portfolio_manager.calculate_portfolio_value()
    plans = DecisionPlanManager().list_plans()
    notifications = NotificationManager().get_all(limit=80)
    rebalance_plan = build_rebalance_plan(
        portfolio_value.get("holdings", []),
        portfolio_value.get("total_value", 0),
        profile=get_current_advice_style(),
        min_trade_amount=500,
    )
    manager = ReviewWorkflowManager()
    workflow = build_review_workflow(
        portfolio_value,
        decision_plans=plans,
        notifications=notifications,
        rebalance_plan=rebalance_plan,
        raw_portfolio=getattr(portfolio_manager, "portfolio", {}),
        history_records=manager.list_records(limit=300),
    )
    return workflow, manager


def _render_trigger_adjuster(item, base):
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager, TRIGGER_LABELS

    plan_id = item.get("source_id", "")
    manager = DecisionPlanManager()
    plan = next((p for p in manager.list_plans() if p.get("id") == plan_id), None)
    triggers = (plan or {}).get("triggers", []) or []
    if not triggers:
        return
    with st.expander("调整复盘线", expanded=False):
        options = list(range(len(triggers)))
        labels = {
            i: TRIGGER_LABELS.get(triggers[i].get("metric"), str(triggers[i].get("metric", "")))
            + " " + str(triggers[i].get("value", ""))
            for i in options
        }
        idx = st.selectbox("选择复盘线", options, format_func=lambda i: labels[i], key=base + "_trig_sel")
        new_val = st.number_input(
            "新阈值", value=float(triggers[idx].get("value", 0)), step=1.0, key=base + "_trig_val"
        )
        if st.button("保存复盘线", key=base + "_trig_save"):
            if manager.update_trigger_value(plan_id, idx, new_val):
                queue_flash("success", "复盘线已更新")
                st.rerun()
            else:
                st.error("更新失败，请到“复盘 → 复盘计划”检查该计划")


def _render_review_item_actions(item, manager, key_prefix):
    import datetime as _dt
    from yaoniu_fund.application.review_workflow import item_to_manual_plan_args

    source = item.get("source", "")
    base = key_prefix + "_" + item.get("id", "")
    note = st.text_input("处理备注", key=base + "_note", placeholder="例如：已复盘，今天先观察")

    snooze_choice = st.selectbox("延后时长", ["明天", "7天", "自定义"], key=base + "_snooze_sel")
    if snooze_choice == "自定义":
        snooze_days = int(st.number_input("自定义天数", min_value=1, max_value=90, value=3, step=1, key=base + "_snooze_days"))
    else:
        snooze_days = 1 if snooze_choice == "明天" else 7

    cols = st.columns(4)
    pos = 0

    if cols[pos].button("标记已处理", key=base + "_done"):
        manager.mark_done(item, note=note)
        st.rerun()
    pos += 1

    if cols[pos].button("延后", key=base + "_snooze"):
        if source == "decision_plan":
            from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
            DecisionPlanManager().snooze_plan(item.get("source_id", ""), days=snooze_days, note=note)
        else:
            until = (_dt.date.today() + _dt.timedelta(days=snooze_days)).strftime("%Y-%m-%d")
            manager.mark_snoozed(item, until, note=note)
        st.rerun()
    pos += 1

    if source == "notification":
        if cols[pos].button("标记已读", key=base + "_read"):
            from yaoniu_fund.application.scheduler import NotificationManager
            NotificationManager().mark_read(item.get("source_id", ""))
            manager.mark_done(item, note=note or "标记已读")
            st.rerun()
        pos += 1

    plan_args = item_to_manual_plan_args(item)
    if plan_args:
        if cols[pos].button("转为AI计划", key=base + "_to_plan"):
            from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
            DecisionPlanManager().add_manual_plan(**plan_args)
            manager.mark_done(item, note=note or "已转为AI计划")
            st.rerun()
        pos += 1

    jump_page = {"concentration": "我的组合", "dca": "我的组合", "news": "基金研究"}.get(source)
    if jump_page:
        if cols[pos].button("跳转处理", key=base + "_jump"):
            if source == "news":
                fund_code = str(item.get("fund_code") or "").strip()
                if fund_code:
                    st.session_state["fund_research_prefill_code"] = fund_code
                request_navigation(
                    jump_page,
                    workspace_target_key=RESEARCH_TARGET_TAB_KEY,
                    subpage="单只分析",
                )
            else:
                request_navigation(jump_page)
        pos += 1

    if source == "decision_plan":
        _render_trigger_adjuster(item, base)


def render_daily_review_workflow(key_prefix="daily_workflow", compact=False):
    from yaoniu_fund.application.review_workflow import PRIORITY_LABELS, workflow_item_rows

    workflow, manager = build_current_review_workflow()
    summary = workflow.get("summary", {})
    st.markdown("### 今日行动（事实与流程清单）")
    st.caption(
        (workflow.get("data_scope", "") or "")
        + " 本清单由本地汇总纪律线/预算/计划触发事实，并附流程提示；"
        "买卖结论以“今天”页远程 AI 为准，不在此本地下发操作指令。"
    )

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("待处理", summary.get("pending", 0))
    with c2:
        st.metric("高优先级", summary.get("high", 0))
    with c3:
        st.metric("中优先级", summary.get("medium", 0))
    with c4:
        st.metric("已处理", summary.get("done", 0))
    st.info(summary.get("headline", "今天暂无待处理行动事项。"))

    items = workflow.get("items", [])
    if not items:
        st.success("今天暂无行动事项，继续按原计划观察。")
        return workflow

    display_items = items[:6] if compact else items
    rows = workflow_item_rows(display_items)
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    if compact and len(items) > len(display_items):
        st.caption("还有 " + str(len(items) - len(display_items)) + " 个事项可在“今天”页处理。")
        return workflow

    pending_items = [item for item in items if item.get("status") != "done"]
    done_items = [item for item in items if item.get("status") == "done"]
    for item in pending_items:
        title = (
            PRIORITY_LABELS.get(item.get("priority"), item.get("priority", ""))
            + "｜"
            + item.get("source_label", "")
            + "｜"
            + item.get("title", "")
        )
        with st.expander(title, expanded=item.get("priority") == "high"):
            if item.get("fund_name") or item.get("fund_code"):
                st.write("对象：" + (item.get("fund_name") or "-") + (" (" + item.get("fund_code", "") + ")" if item.get("fund_code") else ""))
            st.write("处理提示：" + item.get("action", ""))
            if item.get("reason"):
                st.caption("事实：" + item.get("reason", ""))
            _render_review_item_actions(item, manager, key_prefix)

    if done_items:
        with st.expander("今日已处理", expanded=False):
            for item in done_items:
                st.write("- " + item.get("title", "") + "｜" + item.get("handled_at", ""))
                if item.get("handled_note"):
                    st.caption("备注：" + item.get("handled_note", ""))
    return workflow


def render_periodic_review(key_prefix="periodic_review"):
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager, build_periodic_review
    from yaoniu_fund.application.review_workflow import ReviewWorkflowManager

    st.markdown("### 周/月复盘")
    st.caption("汇总区间内的处理历史、组合收益变化和反复触发事项，用于阶段性回顾。不自动交易。")

    # Seed a baseline snapshot on first view so the profit series starts now
    # instead of waiting for the next scheduled daily update.
    snapshot_manager = PortfolioSnapshotManager()
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        portfolio_value = portfolio_manager.calculate_portfolio_value()
    except Exception as e:
        print(f"计算组合市值失败: {e}")
        portfolio_value = {}
    if not any(s.get("date") == today for s in snapshot_manager.list_snapshots()):
        try:
            snapshot_manager.record(portfolio_value)
        except Exception as e:
            print(f"记录组合快照失败: {e}")

    period = st.radio(
        "复盘周期", ["周复盘", "月复盘"], horizontal=True, key=key_prefix + "_period"
    )
    window_days = 7 if period == "周复盘" else 30

    history = ReviewWorkflowManager().list_records(limit=500)
    snapshots = snapshot_manager.list_snapshots()
    report = build_periodic_review(window_days, history_records=history, snapshots=snapshots,
                                   portfolio_value=portfolio_value)

    st.info(report["headline"])
    st.caption("统计区间：" + report["start_date"] + " ~ " + report["end_date"])

    handling = report["handling"]
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("处理事项", handling["total"])
    with c2:
        st.metric("已处理", handling["done"])
    with c3:
        st.metric("已延后", handling["snoozed"])
    with c4:
        st.metric("反复触发", len(report["recurring"]))

    profit = report["profit_change"]
    st.markdown("#### 组合收益变化")
    if profit.get("available"):
        pc1, pc2, pc3 = st.columns(3)
        with pc1:
            st.metric("期末市值", f"{profit['end_value']:,.0f} 元",
                      delta=f"{profit['value_change']:,.0f} 元")
        with pc2:
            st.metric("期初市值", f"{profit['start_value']:,.0f} 元")
        with pc3:
            st.metric("收益率变化", f"{profit['profit_pct_change']:+.2f}%")
        st.caption("基于 " + str(profit["points"]) + " 个每日快照（" + str(profit["start_date"]) + " ~ " + str(profit["end_date"]) + "）")
    else:
        st.warning(profit.get("message", "暂无足够快照。"))

    st.markdown("#### 盈亏来源")
    cur = report["current_attribution"]
    per = report["period_attribution"]
    src_col1, src_col2 = st.columns(2)
    with src_col1:
        st.caption("当前盈亏来源（持有以来累计）")
        if cur.get("available"):
            cur_rows = [{"基金": r["name"], "盈亏": f"{r['profit']:,.0f} 元", "收益率": f"{r['profit_pct']:+.1f}%"}
                        for r in (cur["gainers"] + cur["losers"])]
            st.dataframe(pd.DataFrame(cur_rows), width="stretch", hide_index=True)
        else:
            st.caption("暂无持仓。")
    with src_col2:
        st.caption("区间盈亏贡献（本周期内变化）")
        if per.get("available"):
            per_rows = [{"基金": r["name"], "区间盈亏变化": f"{r['profit_change']:+,.0f} 元"}
                        for r in (per["gainers"] + per["losers"])]
            if per_rows:
                st.dataframe(pd.DataFrame(per_rows), width="stretch", hide_index=True)
                st.caption("基于 " + str(per["points"]) + " 个含持仓明细的快照")
            else:
                st.caption("区间内各基金盈亏基本无变化。")
        else:
            st.info(per.get("message", "区间盈亏贡献数据积累中。"))

    if report["recurring"]:
        st.markdown("#### 反复触发事项")
        st.caption("以下事项在区间内被多次处理或延后，可能未真正解决，建议优先复盘。")
        recurring_rows = [{
            "事项": item.get("title", ""),
            "来源": item.get("source_label", ""),
            "基金": (item.get("fund_name", "") + " (" + item.get("fund_code", "") + ")") if item.get("fund_code") else (item.get("fund_name", "") or "-"),
            "触发天数": item.get("times", 0),
        } for item in report["recurring"]]
        st.dataframe(pd.DataFrame(recurring_rows), width="stretch", hide_index=True)

    if handling["by_source"]:
        st.markdown("#### 处理分布")
        dc1, dc2 = st.columns(2)
        with dc1:
            st.caption("按来源")
            st.dataframe(
                pd.DataFrame([{"来源": k, "次数": v} for k, v in handling["by_source"].items()]),
                width="stretch", hide_index=True,
            )
        with dc2:
            if handling["by_fund"]:
                st.caption("按基金")
                st.dataframe(
                    pd.DataFrame([{"基金": k, "次数": v} for k, v in handling["by_fund"].items()]),
                    width="stretch", hide_index=True,
                )

    st.markdown("#### AI 复盘助理")
    from yaoniu_fund.application.review_assistant import build_review_assistant
    from yaoniu_fund.infrastructure.providers.ai_provider import AIConfigManager
    use_ai = st.checkbox("用 AI 增强追问（需远程 AI，消耗额度）", value=False, key=key_prefix + "_assistant_ai")
    assistant = build_review_assistant(report, config=AIConfigManager().load() if use_ai else None)
    for obs in assistant["observations"]:
        st.write("• " + obs)
    st.caption("可主动复盘的问题：")
    for q in assistant["questions"]:
        st.write("— " + q)
    if use_ai and not assistant["ai_meta"].get("used_ai") and assistant["ai_meta"].get("fallback_reason"):
        st.caption("AI 追问未生效：" + assistant["ai_meta"]["fallback_reason"])
    return report


def render_data_health(key_prefix="data_health"):
    import os
    from yaoniu_fund.application.data_health import NewsFetchStatusManager, build_data_health

    # Green/yellow/gray dots avoid clashing with the app's finance red=up/green=down
    # convention — here green simply means "good/fresh".
    status_dot = {"fresh": "🟢 新鲜", "stale": "🟡 偏旧", "missing": "⚪ 缺失"}

    st.markdown("### 数据源健康中心")
    st.caption("一处查看系统所依赖数据的新鲜度、缓存状态和新闻抓取最近是否成功，帮助判断当前结论的可信度。")

    try:
        portfolio_value = portfolio_manager.calculate_portfolio_value()
    except Exception as e:
        print(f"数据健康中心获取组合市值失败: {e}")
        portfolio_value = {}
    news_status = NewsFetchStatusManager().list_status()
    health = build_data_health(portfolio_value=portfolio_value, news_status=news_status)
    summary = health["summary"]

    # Summary banner colored by overall tone.
    if summary["tone"] == "warning":
        st.warning(summary["headline"])
    elif summary["tone"] == "good":
        st.success(summary["headline"])
    else:
        st.info(summary["headline"])

    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.metric("新鲜", summary["fresh"])
    with m2:
        st.metric("偏旧", summary["stale"])
    with m3:
        st.metric("缺失", summary["missing"])
    with m4:
        st.metric("新闻源异常", summary["failing_news_sources"])

    st.markdown("#### 数据新鲜度")
    freshness_rows = [{
        "数据": s["name"],
        "状态": status_dot.get(s["status"], s["status"]),
        "最后更新": s["last_update"] or "—",
        "说明": s["detail"],
    } for s in health["sources"]]
    st.dataframe(pd.DataFrame(freshness_rows), width="stretch", hide_index=True)

    st.markdown("#### 新闻源抓取状态")
    if news_status:
        news_rows = [{
            "新闻源": s.get("label", ""),
            "状态": "🟢 正常" if s.get("healthy") else "🔴 失败",
            "最近成功": s.get("last_success_at") or "—",
            "最近失败": s.get("last_error_at") or "—",
            "失败原因": (s.get("last_error") or "—") if not s.get("healthy") else "—",
            "连续失败": s.get("consecutive_failures", 0),
        } for s in news_status]
        st.dataframe(pd.DataFrame(news_rows), width="stretch", hide_index=True)
    else:
        st.caption("尚未抓取过新闻。按基金联网查询“最近为什么涨/跌”后，这里会显示各新闻源最近成功/失败状态。")

    st.markdown("#### 缓存与数据管理")
    news_cache_path = "news_attribution_cache.json"
    if os.path.exists(news_cache_path):
        if st.button("清理新闻缓存", key=key_prefix + "_clear_news", help="清理后下次按基金查询会重新联网抓取最新新闻"):
            try:
                os.remove(news_cache_path)
                queue_flash("success", "新闻缓存已清理，下次查询将重新抓取。")
                st.rerun()
            except Exception as exc:
                st.error("清理失败：" + str(exc)[:60])
    else:
        st.caption("当前没有新闻缓存文件，无需清理。")
    return health


def render_decision_review_dashboard(key_prefix="decision_review"):
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    from yaoniu_fund.domain.decision_review import build_decision_review
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager

    st.markdown("### AI 决策复盘闭环")
    st.caption("把 AI 当时建议、你的处理动作和后续收益变化放在一起看；没有足够快照时会明确标记待积累。")
    records = DecisionActionHistoryManager().list_records()
    try:
        portfolio_value = portfolio_manager.calculate_portfolio_value()
    except Exception as e:
        print(f"决策复盘获取组合市值失败: {e}")
        portfolio_value = {}
    snapshots = PortfolioSnapshotManager().list_snapshots()
    review = build_decision_review(records, portfolio_value=portfolio_value, snapshots=snapshots)
    summary = review["summary"]
    st.info(summary["headline"])
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("处理记录", summary["total_records"])
    c2.metric("进入闭环", summary["handled_records"])
    c3.metric("到期复盘", summary["due_reviews"])
    c4.metric("已可校验", summary["evaluated_records"])

    if review["rows"]:
        st.dataframe(pd.DataFrame(review["rows"]).drop(columns=["outcome_level"], errors="ignore"), width="stretch", hide_index=True)
    else:
        st.caption("暂无决策处理记录。先在今日决策单里保存处理动作后，这里会自动积累复盘样本。")

    col1, col2 = st.columns(2)
    with col1:
        if review["by_action"]:
            st.markdown("#### 用户处理分布")
            st.dataframe(pd.DataFrame([
                {"处理动作": action or "未标注", "次数": count}
                for action, count in review["by_action"].items()
            ]), width="stretch", hide_index=True)
    with col2:
        if review["by_confidence"]:
            st.markdown("#### 可信度分布")
            st.dataframe(pd.DataFrame([
                {"可信度": label, "次数": count}
                for label, count in review["by_confidence"].items()
            ]), width="stretch", hide_index=True)


def render_pre_action_simulator(key_prefix="pre_action_simulator"):
    from yaoniu_fund.domain.action_simulator import simulate_action

    st.markdown("### 操作前模拟器")
    st.caption("下单前静态估算金额、单只占比、资产大类和风险预算变化；只做预览，不会写入持仓。")
    try:
        portfolio_value = portfolio_manager.calculate_portfolio_value()
    except Exception as e:
        print(f"操作前模拟器获取组合市值失败: {e}")
        portfolio_value = {}
    holdings = portfolio_value.get("holdings", []) or []
    total_value = float(portfolio_value.get("total_value") or 0)
    options = ["自定义基金"] + [h.get("code", "") + " - " + h.get("name", "") for h in holdings]
    s1, s2, s3 = st.columns([1.2, .8, .8])
    with s1:
        selected = st.selectbox("模拟对象", options, key=key_prefix + "_target")
    with s2:
        action_label = st.selectbox("动作", ["买入/加仓", "卖出/减仓"], key=key_prefix + "_action")
    with s3:
        amount = st.number_input("金额", min_value=0.0, value=1000.0, step=500.0, key=key_prefix + "_amount")

    if selected == "自定义基金":
        f1, f2 = st.columns(2)
        with f1:
            fund_code = st.text_input("基金代码", placeholder="例如：000001", key=key_prefix + "_code")
        with f2:
            fund_name = st.text_input("基金名称", placeholder="用于识别资产类别", key=key_prefix + "_name")
    else:
        fund_code, fund_name = selected.split(" - ", 1)
    action_kind = "sell" if action_label == "卖出/减仓" else "buy"
    simulation = simulate_action(
        holdings,
        total_value,
        action_kind,
        fund_code=fund_code,
        fund_name=fund_name,
        amount=amount,
    )
    st.info(simulation["headline"])
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("单只占比", f"{simulation['before_weight']:.1f}% → {simulation['after_weight']:.1f}%")
    m2.metric("资产大类", simulation["category"])
    m3.metric("大类占比", f"{simulation['category_before_weight']:.1f}% → {simulation['category_after_weight']:.1f}%")
    m4.metric("执行后基金市值", f"{simulation['after_fund_value']:,.0f} 元")
    st.dataframe(pd.DataFrame(simulation["checks"]), width="stretch", hide_index=True)
    for note in simulation["notes"]:
        st.caption("• " + note)


def render_local_data_governance(key_prefix="local_data_governance"):
    from yaoniu_fund.application.local_data_governance import inspect_local_data

    st.markdown("### 本地数据体检")
    st.caption("封版前检查本地 JSON、备份、缓存、重复持仓和待确认申购；这里只读检查，不自动修复。")
    report = inspect_local_data()
    summary = report["summary"]
    if summary["tone"] == "warning":
        st.warning(summary["headline"])
    else:
        st.success(summary["headline"])
    g1, g2, g3, g4 = st.columns(4)
    g1.metric("数据文件", str(summary["files_present"]) + "/" + str(summary["files_total"]))
    g2.metric("损坏文件", summary["invalid_files"])
    g3.metric("体检项", summary["issue_count"])
    g4.metric("本地备份", report["backup"]["count"])

    if report["issues"]:
        st.markdown("#### 需要关注")
        st.dataframe(pd.DataFrame(report["issues"]), width="stretch", hide_index=True)
    with st.expander("数据文件明细", expanded=False):
        st.dataframe(pd.DataFrame(report["files"]), width="stretch", hide_index=True)
    with st.expander("备份与缓存", expanded=False):
        st.write("最近备份：" + (report["backup"]["latest_backup"] or "暂无"))
        st.caption("备份总大小：" + report["backup"]["total_size"])
        if report["cache"]:
            st.dataframe(pd.DataFrame(report["cache"]), width="stretch", hide_index=True)
        else:
            st.caption("暂无可展示缓存文件。")


def build_current_decision_quality(portfolio_value=None, fund_analysis=None, market_attribution=None,
                                   valuation_heat=None, news_attribution=None):
    from yaoniu_fund.application.data_health import NewsFetchStatusManager, build_data_health
    from yaoniu_fund.domain.decision_quality import build_decision_data_quality
    try:
        health = build_data_health(
            portfolio_value=portfolio_value,
            news_status=NewsFetchStatusManager().list_status(),
        )
    except Exception:
        health = {}
    return build_decision_data_quality(
        portfolio_value=portfolio_value,
        fund_analysis=fund_analysis,
        market_attribution=market_attribution,
        valuation_heat=valuation_heat,
        news_attribution=news_attribution,
        data_health=health,
    )


def render_valuation_heat(valuation_heat):
    if not valuation_heat:
        return
    chase_risk = valuation_heat.get("chase_risk", "low")
    tone = {"high": "negative", "medium": "neutral", "low": "positive"}.get(chase_risk, "neutral")
    chips = []
    sentiment = valuation_heat.get("sentiment") or {}
    if sentiment.get("level"):
        chips.append(
            '<span class="state-badge ' + tone + '">情绪 ' + esc(sentiment.get("level", "")) + '</span>'
        )
    indices = [valuation_heat.get("market_valuation") or {}] + (valuation_heat.get("theme_valuations") or [])
    for item in indices:
        if not item or item.get("percentile") is None or not item.get("name"):
            continue
        chips.append(
            '<span class="state-badge ' + tone + '">'
            + esc(item.get("name", "")) + " 分位 " + esc(round(float(item.get("percentile") or 0))) + "%</span>"
        )
    chip_html = " ".join(chips[:4])
    st.markdown(
        '<div class="ai-disclaimer">'
        '<b>估值热度：</b>' + esc(valuation_heat.get("summary", ""))
        + ('<div style="margin-top:8px;">' + chip_html + '</div>' if chip_html else '')
        + '</div>',
        unsafe_allow_html=True,
    )


def render_upgrade_board():
    notes = load_upgrade_notes(limit=4)
    if not notes:
        return

    latest = notes[0]
    bullets = latest.get("bullets", [])[:3]
    bullet_html = "".join("<li>" + esc(item) + "</li>" for item in bullets)
    st.markdown(
        '<div class="upgrade-board">'
        '<div class="upgrade-board-head">'
        '<div>'
        '<div class="upgrade-title">最近升级</div>'
        '<div class="upgrade-theme">' + esc(latest.get("theme", "")) + '</div>'
        '</div>'
        '<span class="state-badge risk-low">' + esc(latest.get("title", "")) + '</span>'
        '</div>'
        '<ul class="upgrade-list">' + bullet_html + '</ul>'
        '</div>',
        unsafe_allow_html=True,
    )

    if len(notes) > 1:
        with st.expander("查看更多升级记录", expanded=False):
            for note in notes[1:]:
                st.markdown("**" + note.get("title", "") + "｜" + note.get("theme", "") + "**")
                for item in note.get("bullets", [])[:4]:
                    st.write("- " + item)


@st.cache_data(ttl=1800, show_spinner=False)
def _gather_extended_advisor_context(fund_code=None):
    """Gather sector momentum, valuation trends, US market data, and
    analysis/decision history for AI advisor context.  Safe to call —
    every sub-fetch is wrapped in its own try/except."""
    from yaoniu_fund.application.valuation_tracker import ValuationTracker
    from yaoniu_fund.application.analysis_history import AnalysisHistoryManager
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager as DecisionActionHistory

    ext = {}

    # Sector momentum via local score engines is disabled (AI-only).
    # Keep valuation/US/history facts only — no scan_score / composite rank.

    # Valuation trend (fast — reads from local history file).
    try:
        vt = ValuationTracker()
        ext["valuation_trend"] = vt.get_market_trend()
    except Exception:
        pass

    # US market data (S&P 500 and NASDAQ).
    try:
        from yaoniu_fund.infrastructure.providers.us_stock import USStockData
        us = USStockData()
        sp500 = us.get_stock_info("^GSPC")
        nasdaq = us.get_stock_info("^IXIC")
        us_data = {}
        if sp500:
            us_data["sp500"] = {
                "price": round(float(sp500.get("price", 0)), 2),
                "change_pct": round(float(sp500.get("change_pct", 0)), 2),
            }
        if nasdaq:
            us_data["nasdaq"] = {
                "price": round(float(nasdaq.get("price", 0)), 2),
                "change_pct": round(float(nasdaq.get("change_pct", 0)), 2),
            }
        if us_data:
            ext["us_market"] = us_data
    except Exception:
        pass

    # Past analysis records for this fund (last 3).
    if fund_code:
        try:
            ah = AnalysisHistoryManager()
            records = ah.list_records(fund_code=fund_code, limit=3)
            if records:
                ext["analysis_history"] = [
                    {
                        "date": str(r.get("created_at", ""))[:10],
                        "annual_return": r.get("annual_return"),
                        "max_drawdown": r.get("max_drawdown"),
                        "sharpe": r.get("sharpe"),
                        "ai_action": r.get("final_action"),
                        "ai_summary": (r.get("ai_summary") or "")[:80],
                    }
                    for r in records
                ]
        except Exception:
            pass

        # Past decision records for this fund (last 3).
        try:
            dah = DecisionActionHistory()
            records = dah.list_records(fund_code=fund_code)[:3]
            if records:
                ext["decision_history"] = [
                    {
                        "date": str(r.get("created_at", ""))[:10],
                        "action": r.get("advisor_kind", ""),
                        "user_action": r.get("user_action", ""),
                        "amount": r.get("executed_amount", 0),
                    }
                    for r in records
                ]
        except Exception:
            pass

    return ext


def render_portfolio_holding_advisor(holdings, portfolio_value):
    st.markdown(
        '<div class="portfolio-section-title">'
        '<h3>AI 持仓决策助理</h3>'
        '<div class="portfolio-section-hint">先问要不要动，再看规则细节。</div>'
        '</div>',
        unsafe_allow_html=True,
    )
    with st.container():
        advisor_col1, advisor_col2 = st.columns([1, 1])
        holding_options = [str(h.get('code', '')) + ' - ' + str(h.get('name', '')) for h in holdings]
        with advisor_col1:
            selected_holding_label = st.selectbox(
                "选择要咨询的持仓",
                holding_options,
                key="holding_advisor_select",
            )
        with advisor_col2:
            preset_question = st.selectbox(
                "快捷问题",
                [
                    "我已经涨了不少，要不要止盈？",
                    "最近为什么涨？",
                    "最近为什么跌？",
                    "现在是不是追高位置？",
                    "这只基金继续拿还是卖？",
                    "现在还能不能继续定投？",
                    "如果回撤了，我要不要补仓？",
                    "帮我制定一个分批卖出计划",
                ],
                key="holding_advisor_preset",
            )
        custom_question = st.text_input(
            "自定义问题",
            placeholder="例如：我盈利 20% 了，想卖又怕继续涨，怎么处理更稳？",
            key="holding_advisor_custom_question",
        )
        # News, fund flow, and AI direction tagging are always enabled.

        if st.button("问 AI 持仓决策助理", type="primary", key="ask_holding_advisor"):
            selected_code = selected_holding_label.split(" - ")[0]
            selected_holding = next((h for h in holdings if h.get('code') == selected_code), None)
            raw_holding = portfolio_manager.get_holding(selected_code) or {}
            question = custom_question.strip() or preset_question

            if not selected_holding:
                st.warning("未找到选中的持仓，请刷新后重试。")
            else:
                with st.spinner("正在组装事实包并请求远程 AI..."):
                    import importlib
                    from yaoniu_fund.infrastructure.providers import ai_provider

                    ai_provider = importlib.reload(ai_provider)

                    try:
                        fund_result = cached_fund_analysis(selected_code)
                    except Exception as exc:
                        st.warning("基金客观分析暂不可用，将尽量用持仓事实问远程 AI：" + str(exc)[:80])
                        fund_result = {}
                    # Multi-signal local algorithms disabled (facts-only → AI).
                    signal_analysis = {}
                    holding_for_context = dict(selected_holding)
                    total_value_for_weight = float(portfolio_value.get('total_value') or 0)
                    holding_amount = float(holding_for_context.get('amount') or 0)
                    holding_for_context['portfolio_weight_pct'] = round(
                        holding_amount / total_value_for_weight * 100,
                        2,
                    ) if total_value_for_weight > 0 else 0
                    single_portfolio_risk = portfolio_risk_manager.evaluate(
                        selected_code,
                        fund_result.get('name', selected_holding.get('name', selected_code)),
                        portfolio_value,
                        candidate_analysis=fund_result,
                        planned_amount=0,
                    )
                    market_fund_flow = st.session_state.get("market_fund_flow") or {}
                    from yaoniu_fund.infrastructure.providers.earnings_report import get_earnings_report
                    from yaoniu_fund.infrastructure.providers.fund_flow import (
                        get_individual_fund_flow,
                        get_market_fund_flow,
                    )

                    market_fund_flow = get_market_fund_flow()
                    # Top holding stock detail (top-1 only to limit rate-limit risk).
                    top_holdings = (fund_result.get('holdings_analysis') or {}).get('top5') or []
                    extra = []
                    if top_holdings:
                        stock_code = str(top_holdings[0].get('code', '')).strip()
                        stock_name = str(top_holdings[0].get('name', '')).strip()
                        if stock_code.isdigit() and len(stock_code) == 6:
                            market = "sh" if stock_code.startswith("6") else "sz"
                            try:
                                indiv = get_individual_fund_flow(stock_code, market)
                                if indiv.get("available"):
                                    extra.append("重仓股" + stock_name + "：" + indiv["headline"])
                            except Exception:
                                pass
                            try:
                                earn = get_earnings_report(stock_code)
                                if earn.get("available"):
                                    extra.append("重仓股" + stock_name + " 业绩：" + earn["headline"])
                            except Exception:
                                pass
                    if extra and market_fund_flow.get("available"):
                        market_fund_flow = dict(market_fund_flow)
                        market_fund_flow["headline"] = market_fund_flow.get("headline", "") + " " + " ".join(extra)
                    elif extra:
                        market_fund_flow = {"available": True, "headline": " ".join(extra)}
                    st.session_state["market_fund_flow"] = market_fund_flow

                    from yaoniu_fund.application.analysis.market_attribution import get_market_attribution

                    market_attribution = get_market_attribution(
                        fund_result.get('name', selected_holding.get('name', selected_code)),
                        selected_code,
                        holding_for_context,
                        holdings_analysis=fund_result.get('holdings_analysis'),
                        market_fund_flow=market_fund_flow,
                    )
                    from yaoniu_fund.application.analysis.valuation_heat import get_valuation_heat

                    valuation_heat = get_valuation_heat(
                        fund_result.get('name', selected_holding.get('name', selected_code)),
                        selected_code,
                        themes=market_attribution.get('themes'),
                        sentiment_provider=enhanced_analyzer.tech_analyzer.get_market_sentiment,
                        valuation_provider=enhanced_analyzer.tech_analyzer.get_valuation_percentile,
                    )
                    news_key = "news_attribution_" + selected_code
                    news_attribution = st.session_state.get(news_key) or {}
                    from yaoniu_fund.application.analysis.news_attribution import get_news_attribution

                    news_attribution = get_news_attribution(
                        fund_result.get('name', selected_holding.get('name', selected_code)),
                        selected_code,
                        market_attribution=market_attribution,
                        holdings_analysis=fund_result.get('holdings_analysis'),
                        ai_config=ai_provider.AIConfigManager().load(),
                        tag_direction=True,
                    )
                    st.session_state[news_key] = news_attribution
                    data_scope = "当前回答基于页面持仓、基金历史表现、多信号分析、组合风险、主要指数/主题归因、市场估值热度、大盘资金流向和相关新闻事件"
                    if news_attribution.get("available"):
                        data_scope += "，已纳入新闻利好/利空判断"
                    data_scope += "。"
                    data_quality = build_current_decision_quality(
                        portfolio_value=portfolio_value,
                        fund_analysis=fund_result,
                        market_attribution=market_attribution,
                        valuation_heat=valuation_heat,
                        news_attribution=news_attribution,
                    )
                    ext_ctx = _gather_extended_advisor_context(selected_code)
                    advisor_context = {
                        "advice_style": get_current_advice_style(),
                        "holding": holding_for_context,
                        "dca_plan": raw_holding.get('dca_plan') or {},
                        "portfolio_summary": {
                            "total_cost": portfolio_value.get('total_cost', 0),
                            "total_value": portfolio_value.get('total_value', 0),
                            "total_profit": portfolio_value.get('total_profit', 0),
                            "total_profit_pct": portfolio_value.get('total_profit_pct', 0),
                            "daily_profit": portfolio_value.get('daily_profit', 0),
                            "daily_profit_pct": portfolio_value.get('daily_profit_pct', 0),
                            "holding_count": len(holdings),
                        },
                        "fund_analysis": fund_result,
                        "signal_analysis": signal_analysis,
                        "portfolio_risk": single_portfolio_risk,
                        "market_attribution": market_attribution,
                        "valuation_heat": valuation_heat,
                        "news_attribution": news_attribution,
                        "data_quality": data_quality,
                        "data_scope": data_scope,
                        **ext_ctx,
                    }
                    holding_advice = ai_provider.get_ai_holding_decision_advice(
                        holding_context=advisor_context,
                        question=question,
                        config=ai_provider.AIConfigManager().load(),
                    )
                    st.session_state["holding_decision_plan_payload"] = {
                        "advice": holding_advice,
                        "holding_context": advisor_context,
                        "question": question,
                    }
                render_market_attribution(advisor_context.get("market_attribution"))
                render_news_attribution(advisor_context.get("news_attribution"))
                render_valuation_heat(advisor_context.get("valuation_heat"))
                render_holding_decision_advice(holding_advice)
                render_decision_plan_save(st.session_state.get("holding_decision_plan_payload"), "holding")
        elif st.session_state.get("holding_decision_plan_payload"):
            render_decision_plan_save(st.session_state.get("holding_decision_plan_payload"), "holding")


def _load_watch_candidates_for_allocation():
    """Personal watchlist → fact-pack candidates (no local ranking scores)."""
    from yaoniu_fund.application.valuation_tracker import ValuationTracker

    items = ValuationTracker().list_watch_items()
    candidates = []
    for it in items:
        code = str(it.get("code") or "").strip()
        if not code:
            continue
        candidates.append({
            "code": code,
            "name": it.get("name") or portfolio_manager.get_fund_name(code) or code,
            "reason": it.get("reason") or "",
            "note": it.get("note") or "",
            "max_drawdown": it.get("max_drawdown"),
            "sources": list(it.get("sources") or ["观察列表"]),
        })
    return candidates


def _drawdown_alert_to_candidate(alert):
    details = alert.get("details") or {}
    code = str(alert.get("fund_code", "")).strip()
    if not code or code == "MARKET":
        return None
    return {
        "code": code,
        "name": alert.get("fund_name") or portfolio_manager.get_fund_name(code),
        "message": alert.get("message", ""),
        "max_drawdown": details.get("drawdown") or details.get("current_drawdown"),
        "sources": ["系统提醒"],
    }


def render_advisor_allocation_plan(plan):
    rows = (plan or {}).get("rows", []) or []
    if not rows:
        return
    st.markdown("##### 本次资金方案")
    st.info(plan.get("summary", ""))
    table_rows = []
    for row in rows:
        table_rows.append({
            "类型": row.get("type", ""),
            "标的": row.get("name", ""),
            "金额": f"{float(row.get('amount') or 0):,.0f} 元",
            "首笔": f"{float(row.get('first_amount') or 0):,.0f} 元",
            "节奏": row.get("schedule", ""),
            "原因": row.get("reason", ""),
        })
    st.dataframe(pd.DataFrame(table_rows), width="stretch", hide_index=True)
    st.caption(plan.get("data_scope", ""))


def render_capital_allocation_assistant(holdings, portfolio_value, key_prefix="capital_allocation"):
    from yaoniu_fund.domain.capital_allocator import (
        CAPITAL_MODE_NEW_MONEY,
        CAPITAL_MODE_TARGET_TOTAL,
        build_capital_allocation_plan,
    )
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager

    with st.expander("资金配置助理", expanded=False):
        st.caption("输入一笔资金，系统按目标比例与风险预算做本地金额分拆测算（算术规划）。是否真正买入/加仓以远程 AI 决策为准。")
        c1, c2, c3 = st.columns([1.1, 1.6, 1])
        with c1:
            input_amount = st.number_input(
                "资金金额(元)",
                min_value=0.0,
                value=600000.0,
                step=10000.0,
                key=key_prefix + "_amount",
            )
        with c2:
            mode_label = st.selectbox(
                "资金口径",
                ["新增可投资资金，不包括当前持仓", "最终总资产，包括当前持仓"],
                key=key_prefix + "_mode",
            )
        with c3:
            min_item_amount = st.number_input(
                "最小单项金额(元)",
                min_value=500.0,
                value=3000.0,
                step=500.0,
                key=key_prefix + "_min_item",
            )
        mode = CAPITAL_MODE_NEW_MONEY if mode_label.startswith("新增") else CAPITAL_MODE_TARGET_TOTAL
        st.caption("当前建议风格：" + get_current_advice_style() + "；风格影响本测算的首笔比例与现金留存，不替代 AI 买卖结论。")

        if st.button("生成资金配置方案", type="primary", key=key_prefix + "_run"):
            snapshots = PortfolioSnapshotManager().list_snapshots()
            plan = build_capital_allocation_plan(
                holdings=holdings,
                current_total=portfolio_value.get("total_value", 0),
                input_amount=input_amount,
                capital_mode=mode,
                advice_style=get_current_advice_style(),
                snapshots=snapshots,
                watch_candidates=_load_watch_candidates_for_allocation(),
                min_item_amount=min_item_amount,
            )
            st.session_state[key_prefix + "_plan"] = plan

        plan = st.session_state.get(key_prefix + "_plan")
        if not plan:
            return

        st.info(plan["summary"])
        m1, m2, m3, m4, m5 = st.columns(5)
        with m1:
            st.metric("当前持仓市值", f"{plan['current_total']:,.0f} 元")
        with m2:
            st.metric("本次可规划新增", f"{plan['deployable_amount']:,.0f} 元")
        with m3:
            st.metric("规划后组合规模", f"{plan['target_total']:,.0f} 元")
        with m4:
            st.metric("首笔合计", f"{plan['first_amount']:,.0f} 元")
        with m5:
            st.metric("暂留现金", f"{plan['reserve_amount']:,.0f} 元")

        category_rows = []
        for row in plan.get("category_rows", []):
            category_rows.append({
                "资产类别": row["category"],
                "当前占比": f"{row['current_pct']:.1f}%",
                "目标占比": f"{row['target_pct']:.1f}%",
                "目标金额": f"{row['target_amount']:,.0f}",
                "缺口金额": f"{row['deficit_amount']:,.0f}",
            })
        st.markdown("**目标缺口**")
        st.dataframe(pd.DataFrame(category_rows), width="stretch", hide_index=True)

        rows = []
        for row in plan.get("rows", []):
            rows.append({
                "类型": row["type"],
                "资产类别": row["category"],
                "基金": row["name"] + (" (" + row["code"] + ")" if row.get("code") else ""),
                "建议金额": f"{row['amount']:,.0f}",
                "首笔": f"{row['first_amount']:,.0f}",
                "执行方式": row["schedule"],
                "理由": row["reason"],
            })
        st.markdown("**资金配置方案**")
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        st.caption(plan.get("data_scope", ""))


def render_analysis_history_panel(history_manager):
    """Render saved results from successful fund-analysis runs."""
    st.markdown("---")
    st.markdown("### 最近分析历史")

    col_filter, col_clear = st.columns([3, 1])
    with col_filter:
        history_filter = st.text_input(
            "按基金代码筛选",
            placeholder="留空查看全部",
            key="analysis_history_filter",
        ).strip()
    with col_clear:
        st.write("")
        st.write("")
        if st.button("清空历史", key="clear_analysis_history"):
            history_manager.clear()
            queue_flash("success", "历史记录已清空")
            st.rerun()

    records = history_manager.list_records(
        fund_code=history_filter or None,
        limit=20,
    )

    if not records:
        st.info("暂无基金分析历史")
        return

    for record in records:
        title = (
            record.get("created_at", "")
            + "  "
            + record.get("fund_code", "")
            + "  "
            + record.get("fund_name", "N/A")
        )
        with st.expander(title):
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                st.metric("年化收益", format_history_percent(record.get("annual_return")))
            with c2:
                st.metric("最大回撤", format_history_percent(record.get("max_drawdown")))
            with c3:
                st.metric("夏普比率", str(record.get("sharpe", "N/A")))
            with c4:
                st.metric("AI 结论", str(record.get("final_action", "N/A")))

            st.write("记录说明：" + str(record.get("final_reason", "N/A")))
            st.write("分析时持仓状态：" + ("已有持仓" if record.get("existing_holding") else "未持仓"))
            st.write("计划金额：" + f"{float(record.get('planned_amount') or 0):,.0f}" + " 元")
            if record.get("ai_summary"):
                st.info(record.get("ai_summary"))

            if st.button("删除这条记录", key="delete_history_" + str(record.get("id"))):
                history_manager.delete_record(record.get("id"))
                queue_flash("success", "已删除该条历史")
                st.rerun()


def render_beginner_guide():
    """渲染新手上手指南。"""
    from yaoniu_fund.application.ai_explainer import get_beginner_guide

    guide = get_beginner_guide()
    steps = []
    for index, step in enumerate(guide.get("steps", []), start=1):
        steps.append(
            '<div class="guide-step">'
            '<div class="guide-step-num">STEP ' + esc(index) + '</div>'
            '<div class="guide-step-title">' + esc(step.get("title", "")) + '</div>'
            '<div class="guide-step-detail">' + esc(step.get("detail", "")) + '</div>'
            '<div class="metric-note">入口：' + esc(step.get("target", "")) + '</div>'
            '</div>'
        )
    rules = "".join("<li>" + esc(rule) + "</li>" for rule in guide.get("rules", []))

    st.markdown(
        '<div class="guide-panel">'
        '<div class="guide-hero">'
        '<div class="guide-title">' + esc(guide.get("title", "新手上手指南")) + '</div>'
        '<div class="guide-intro">' + esc(guide.get("intro", "")) + '</div>'
        '</div>'
        '<div class="guide-grid">' + ''.join(steps) + '</div>'
        '<div class="guide-rules">'
        '<div class="guide-section-title">新手先记住这几条</div>'
        '<ul class="ai-list">' + rules + '</ul>'
        '</div>'
        '</div>',
        unsafe_allow_html=True
    )


def render_system_alerts(show_close=False, key_prefix="alerts"):
    """Render system alerts in one reusable place."""
    from yaoniu_fund.application.scheduler import NotificationManager

    nm = NotificationManager()
    alerts = normalize_alerts_for_display(nm.get_all())

    st.markdown("### 系统提醒")
    if alerts:
        for alert in reversed(alerts):
            is_high = alert.get('priority') == 'high'
            is_read = alert.get('read', False)

            opacity = '0.5' if is_read else '1'
            alert_class = ' high' if is_high else ''

            st.markdown(
                '<div class="alert-card' + alert_class + '" style="opacity:' + opacity + ';">'
                '<div style="display:flex;justify-content:space-between;align-items:center;">'
                '<div class="alert-title">' + esc(alert.get('type', '提醒')) + '</div>'
                '<div style="color:#5f6f83;font-size:12px;">' + esc(alert.get('created_at', '')) + '</div>'
                '</div>'
                '<div class="alert-message">' + esc(alert.get('message', '')) + '</div>'
                '<div style="color:#5f6f83;font-size:12px;margin-top:6px;">' + esc(alert.get('fund_name', '')) + ' (' + esc(alert.get('fund_code', '')) + ')</div>'
                '</div>',
                unsafe_allow_html=True
            )

        st.caption("说明：仅浏览列表不会自动已读；请点「全部标记为已读」才会清掉侧边栏未读数。")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("全部标记为已读", key=key_prefix + "_mark_all_read"):
                nm.mark_all_read()
                # Side-bar unread uses a short cache; clear so count drops immediately.
                try:
                    st.cache_data.clear()
                except Exception:
                    pass
                st.session_state['show_alerts'] = False
                queue_flash("success", "已全部标记为已读。")
                st.rerun()
        if show_close:
            with col2:
                if st.button("关闭", key=key_prefix + "_close"):
                    st.session_state['show_alerts'] = False
                    st.rerun()
    else:
        st.info("暂无提醒")
        if show_close and st.button("关闭", key=key_prefix + "_close_empty"):
            st.session_state['show_alerts'] = False
            st.rerun()

def _load_ui_prefs_into_session(force=False):
    """Load personal display toggles once per session (or force after save)."""
    if force or "_ui_prefs" not in st.session_state:
        from yaoniu_fund.ui.preferences import load_ui_prefs
        st.session_state["_ui_prefs"] = load_ui_prefs()
    return st.session_state["_ui_prefs"]


def ui_on(module_id):
    """Whether a front-end module should render (personal tick list)."""
    try:
        from yaoniu_fund.ui.preferences import is_module_on
        return is_module_on(module_id, _load_ui_prefs_into_session())
    except Exception:
        return True


_MAIN_NAV_TARGET_KEY = "_main_nav_target"


def request_navigation(page, *, workspace_target_key="", subpage=""):
    """Queue a safe main-page/subpage jump for the next Streamlit rerun."""
    st.session_state[_MAIN_NAV_TARGET_KEY] = page
    if workspace_target_key and subpage:
        st.session_state[workspace_target_key] = subpage
    st.rerun()


def render_app_shell():
    with st.sidebar:
        st.markdown("## 要牛基金")
        st.markdown("---")
        _load_ui_prefs_into_session()
        st.session_state["focus_mode"] = not ui_on("console_extra")

        nav_options = build_navigation_options()
        requested_page = st.session_state.pop(_MAIN_NAV_TARGET_KEY, None)
        st.session_state["main_nav"] = resolve_navigation_page(
            requested_page or st.session_state.get("main_nav"),
        )
        page = st.radio(
            "导航",
            nav_options,
            label_visibility="collapsed",
            key="main_nav",
            format_func=navigation_page_label,
        )

        if st.session_state.get("_nav_last_page") != page:
            st.session_state["_nav_last_page"] = page

        from yaoniu_fund.infrastructure.providers.ai_provider import AIConfigManager

        ai_config_manager = AIConfigManager()
        ai_config = ai_config_manager.load()
        current_advice_style = normalize_advice_style(ai_config.get("advice_style"))
        st.session_state["global_advice_style"] = current_advice_style

        # Do NOT cache unread count: mark_read/mark_all_read must update sidebar immediately.
        from yaoniu_fund.application.scheduler import NotificationManager as _NM
        unread = normalize_alerts_for_display(_NM().get_unread())
        if unread:
            st.markdown("---")
            b1, b2 = st.columns(2)
            with b1:
                if st.button("提醒 " + str(len(unread)) + " 条", key="view_alerts", use_container_width=True):
                    request_navigation(
                        "工具箱",
                        workspace_target_key=TOOLS_TARGET_TAB_KEY,
                        subpage="提醒收件箱",
                    )
            with b2:
                if st.button("全部已读", key="sidebar_mark_all_read", use_container_width=True):
                    _NM().mark_all_read()
                    try:
                        st.cache_data.clear()
                    except Exception:
                        pass
                    queue_flash("success", "已全部标记为已读。")
                    st.rerun()

        st.markdown("---")
        if st.button("更新数据", key="manual_update", use_container_width=True):
            with st.spinner("正在更新数据与提醒..."):
                from yaoniu_fund.application.scheduler import daily_update
                daily_update(instances={
                    'pm': portfolio_manager,
                    'ea': enhanced_analyzer,
                })
                st.cache_data.clear()
                fund_analyzer._nav_cache.clear()
                fund_analyzer._analysis_cache.clear()
                fund_analyzer.holdings._holding_cache.clear()
                queue_flash("success", "数据与提醒已更新。")
                st.rerun()

    render_page_header(page)
    render_queued_flash()

    return page


page = None if YAONIU_IMPORT_ONLY else render_app_shell()


def show_dashboard():
    st.markdown("### 市场概览")

    @st.cache_data(ttl=300)
    def get_market_data():
        sentiment = enhanced_analyzer.tech_analyzer.get_market_sentiment()
        valuation = enhanced_analyzer.tech_analyzer.get_valuation_percentile()
        return sentiment, valuation
    
    @st.cache_data(ttl=60)
    def get_portfolio_data():
        return portfolio_manager.calculate_portfolio_value()
    
    # 显示加载进度
    progress = st.progress(0, text="正在加载市场数据...")
    progress.progress(30, text="正在获取市场情绪...")
    sentiment, valuation = get_market_data()
    progress.progress(60, text="正在获取持仓数据...")
    portfolio_value = get_portfolio_data()
    progress.progress(100, text="加载完成！")
    progress.empty()

    score = sentiment["score"]
    score_width = max(0, min(100, float(score)))
    desc = sentiment.get("description", "")
    pe = valuation["pe_percentile"]
    pe_width = max(0, min(100, float(pe)))
    vdesc = valuation.get("description", "")
    total_val = f"{portfolio_value['total_value']:,.0f}"
    profit = portfolio_value['total_profit']
    profit_val = f"{profit:,.0f}"
    profit_pct = f"{portfolio_value['total_profit_pct']:.2f}"
    pc = portfolio_tone(profit)
    daily_profit = float(portfolio_value.get('daily_profit') or 0)
    daily_profit_pct = float(portfolio_value.get('daily_profit_pct') or 0)
    daily_class = portfolio_tone(daily_profit)
    daily_text = portfolio_signed_number(daily_profit, 0) + ' 元 (' + portfolio_signed_number(daily_profit_pct, 2) + '%)'
    cnt = len(portfolio_value.get("holdings", []) or [])

    if cnt == 0:
        portfolio_fact = "暂无持仓（事实）。买卖结论请到“今天”页由远程 AI 判断。"
    elif profit >= 0:
        portfolio_fact = "组合当前浮盈 " + esc(profit_pct) + "%（事实）。是否止盈/加仓由远程 AI 判断。"
    else:
        portfolio_fact = "组合当前浮亏 " + esc(profit_pct) + "%（事实）。是否补仓/减仓由远程 AI 判断。"

    dashboard_html = (
        '<div class="dashboard-top">'
        '<div class="dashboard-metrics">'
        '<div class="metric-card">'
        '<div class="metric-label">市场情绪</div>'
        '<div class="metric-value">' + esc(score) + '/100</div>'
        '<div class="progress-track"><div class="progress-fill" style="width: ' + esc(score_width) + '%;"></div></div>'
        '<div style="color:#182230;font-size:14px;font-weight:700;margin-top:10px;">' + esc(sentiment["level"]) + '</div>'
        '<div class="metric-note">' + esc(desc) + '</div>'
        '<div class="metric-note"><b>情绪阶段:</b> 极度偏弱(0-20) > 偏弱(20-40) > 中性(40-60) > 偏热(60-80) > 极度偏热(80-100)</div>'
        '</div>'
        '<div class="metric-card">'
        '<div class="metric-label">价格分位</div>'
        '<div class="metric-value">' + esc(pe) + '%</div>'
        '<div class="progress-track"><div class="progress-fill" style="width: ' + esc(pe_width) + '%;"></div></div>'
        '<div style="color:#182230;font-size:14px;font-weight:700;margin-top:10px;">' + esc(valuation["level"]) + '</div>'
        '<div class="metric-note">' + esc(vdesc) + '</div>'
        '<div class="metric-note"><b>价格分位:</b> 低位(0-20) > 偏低(20-40) > 中性(40-60) > 偏高(60-80) > 高位(80-100)</div>'
        '</div>'
        '<div class="metric-card">'
        '<div class="metric-label">持仓总价值</div>'
        '<div class="metric-value">' + esc(total_val) + ' 元</div>'
        '<div class="' + pc + '" style="font-size:14px;margin-top:10px;font-weight:700;">' + esc(profit_val) + ' 元 (' + esc(profit_pct) + '%)</div>'
        '<div class="' + daily_class + '" style="font-size:12px;margin-top:6px;font-weight:700;">最近净值日 ' + esc(daily_text) + '</div>'
        '</div>'
        '<div class="metric-card">'
        '<div class="metric-label">持仓数量</div>'
        '<div class="metric-value">' + esc(cnt) + '</div>'
        '<div class="metric-note">只基金</div>'
        '</div>'
        '</div>'
        '<div class="insight-panel">'
        '<div class="insight-title">今日事实（非买卖结论）</div>'
        '<div class="insight-kv"><div class="insight-label">市场</div><div class="insight-value">' + esc(sentiment["level"]) + '，情绪 ' + esc(score) + '/100。</div></div>'
        '<div class="insight-kv"><div class="insight-label">位置</div><div class="insight-value">' + esc(valuation["level"]) + '，价格分位 ' + esc(pe) + '%。</div></div>'
        '<div class="insight-kv"><div class="insight-label">组合</div><div class="insight-value">' + portfolio_fact + '</div></div>'
        '<div class="insight-kv"><div class="insight-label">日收益</div><div class="insight-value">' + esc(daily_text) + '（T+1 净值）</div></div>'
        '<div class="insight-kv"><div class="insight-label">结论</div><div class="insight-value">买卖/定投/止盈只看“今天”页远程 AI，本页只展示客观读数。</div></div>'
        '</div>'
        '</div>'
    )
    st.markdown(dashboard_html, unsafe_allow_html=True)
    render_upgrade_board()

    st.markdown("---")

    # ========== 全球市场指数 ==========
    st.markdown("### 全球市场")

    @st.cache_data(ttl=300, show_spinner=False)
    def get_index_data(symbol, name, market='a'):
        def _fetch():
            if market == 'a':
                df = ak.stock_zh_index_daily(symbol=symbol)
            elif market == 'hk':
                df = ak.stock_hk_index_daily_sina(symbol=symbol)
            else:
                df = ak.index_us_stock_sina(symbol=symbol)
            if df is not None and len(df) >= 2:
                close = float(df.iloc[-1]['close'])
                prev = float(df.iloc[-2]['close'])
                change = (close - prev) / prev * 100 if prev != 0 else 0
                return {'name': name, 'price': close, 'change': round(change, 2)}
            return None

        result, timed_out = run_with_timeout(_fetch, timeout_seconds=4)
        if timed_out:
            return {'name': name, 'error': '数据源请求超时'}
        if result:
            return result
        return {'name': name, 'error': '数据暂不可用'}

    def render_index_row(indices):
        cols = st.columns(len(indices))
        for i, item in enumerate(indices):
            symbol, name, market = item[0], item[1], item[2]
            data = get_index_data(symbol, name, market)
            with cols[i]:
                if data and not data.get('error'):
                    color = "#dc2626" if data['change'] >= 0 else "#16a34a"
                    sign = "+" if data['change'] >= 0 else ""
                    arrow = "↑" if data['change'] >= 0 else "↓"
                    index_html = (
                        '<div style="background:#ffffff;border-radius:8px;padding:16px;text-align:center;border:1px solid #d9e2ec;box-shadow:0 1px 2px rgba(24,34,48,0.04);">'
                        '<div style="color:#64748b;font-size:13px;margin-bottom:6px;">' + name + '</div>'
                        '<div style="color:#1e293b;font-size:20px;font-weight:700;">' + f"{data['price']:,.2f}" + '</div>'
                        '<div style="color:' + color + ';font-size:15px;font-weight:600;margin-top:4px;">' + arrow + ' ' + sign + f"{data['change']}" + '%</div>'
                        '</div>'
                    )
                    st.markdown(index_html, unsafe_allow_html=True)
                else:
                    index_html = (
                        '<div style="background:#ffffff;border-radius:8px;padding:16px;text-align:center;border:1px solid #d9e2ec;box-shadow:0 1px 2px rgba(24,34,48,0.04);">'
                        '<div style="color:#64748b;font-size:13px;margin-bottom:6px;">' + esc(name) + '</div>'
                        '<div style="color:#64748b;font-size:14px;font-weight:700;">数据暂不可用</div>'
                        '<div style="color:#94a3b8;font-size:12px;margin-top:6px;">稍后刷新重试</div>'
                        '</div>'
                    )
                    st.markdown(index_html, unsafe_allow_html=True)

    # A股指数
    a_indices = [
        ('sh000001', '上证指数', 'a'),
        ('sz399001', '深证成指', 'a'),
        ('sz399006', '创业板指', 'a'),
        ('sh000300', '沪深300', 'a'),
        ('sh000905', '中证500', 'a'),
    ]

    # 美股指数
    us_indices = [
        ('.IXIC', '纳斯达克', 'us'),
        ('.INX', '标普500', 'us'),
        ('.DJI', '道琼斯', 'us'),
    ]

    # 港股指数
    hk_indices = [
        ('HSI', '恒生指数', 'hk'),
    ]

    st.markdown("**A股**")
    render_index_row(a_indices)

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**美股**")
        render_index_row(us_indices)
    with c2:
        st.markdown("**港股**")
        render_index_row(hk_indices)

    st.markdown("---")
    st.markdown("### 科技赛道热度")

    sectors = enhanced_analyzer.tech_analyzer.tech_sectors
    sector_data = []
    for name, info in sectors.items():
        sector_data.append({
            '赛道': name,
            '热度': info['hotness'],
            '周期': info['cycle']
        })

    df_sectors = pd.DataFrame(sector_data)

    fig = px.bar(
        df_sectors,
        x='赛道',
        y='热度',
        color='热度',
        color_continuous_scale=[[0, '#22c55e'], [0.5, '#f59e0b'], [1, '#ef4444']],
        text='热度'
    )
    fig.update_traces(textposition='outside')
    fig.update_layout(
        showlegend=False,
        paper_bgcolor='rgba(0,0,0,0)',
        plot_bgcolor='rgba(0,0,0,0)',
        xaxis=dict(gridcolor='#e2e8f0', color='#334155'),
        yaxis=dict(gridcolor='#e2e8f0', color='#334155'),
        yaxis_range=[0, 110],
        height=400,
        margin=dict(l=40, r=40, t=30, b=50),
        font=dict(color='#334155')
    )
    st.plotly_chart(fig, use_container_width=True)

def show_beginner_guide():
    st.markdown("### 新手指南")
    render_beginner_guide()

    st.markdown("---")
    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown(
            '<div class="metric-card"><div class="metric-label">第一优先级</div>'
            '<div class="metric-value">组合</div>'
            '<div class="metric-note">先确认你现在持有什么，比例是否过度集中。</div></div>',
            unsafe_allow_html=True
        )
    with col2:
        st.markdown(
            '<div class="metric-card"><div class="metric-label">第二优先级</div>'
            '<div class="metric-value">信号</div>'
            '<div class="metric-note">再看基金自身收益、回撤、趋势和重仓质量。</div></div>',
            unsafe_allow_html=True
        )
    with col3:
        st.markdown(
            '<div class="metric-card"><div class="metric-label">最后看</div>'
            '<div class="metric-value">动作</div>'
            '<div class="metric-note">AI 决策大脑会给出是否新增和新增上限。</div></div>',
            unsafe_allow_html=True
        )

    st.markdown("---")
    st.markdown("### 一个简单例子")
    st.info(
        "如果某只科技基金客观指标很好，但你的持仓里科技/QDII 已经很重，远程 AI 可能仍建议观望或小仓位。"
        "这不是否定基金，而是在保护组合不要过度押注同一个方向。本地不会写死买卖标签。"
    )


def _dca_widget_suffix(event_id):
    return hashlib.sha256(str(event_id or "").encode("utf-8")).hexdigest()[:16]


def render_dca_confirmation_center(manager):
    """Render an AI-independent, event-scoped DCA confirmation workflow."""
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        preview_dca_confirmation,
        skip_dca_event,
    )

    prepared = prepare_dca_confirmation_center(manager)
    if not prepared.get("ok"):
        st.error("定投确认中心暂不可用：" + str(prepared.get("error") or "账本数据无效"))
        return

    pending_events = list_dca_events(manager, status="pending")
    if not isinstance(pending_events, list):
        st.error(
            "定投事项读取失败："
            + str((pending_events or {}).get("error") or "账本事项数据无效")
        )
        return
    if not pending_events:
        return

    event_by_id = {
        str(event.get("event_id") or ""): event
        for event in pending_events
        if str(event.get("event_id") or "")
    }
    event_ids = list(event_by_id)
    if not event_ids:
        return

    st.warning(
        "有 " + str(len(event_ids)) + " 个定投计划日待处理。"
        "这里记录真实成交事实，与 AI 建议无关，也不会连接支付宝或券商下单。"
        "只有确认成交才更新成本和份额；标记未执行只关闭该计划日提醒。"
    )
    involved_funds = {str(event.get("code") or "") for event in pending_events}
    earliest_date = min(str(event.get("scheduled_date") or "") for event in pending_events)
    metric_cols = st.columns(3)
    metric_cols[0].metric("待处理计划日", len(event_ids))
    metric_cols[1].metric("涉及基金", len(involved_funds))
    metric_cols[2].metric("最早计划日", earliest_date)

    selected_key = "dca_confirm_selected_event_id"
    if st.session_state.get(selected_key) not in event_by_id:
        st.session_state[selected_key] = event_ids[0]
    selected_id = st.selectbox(
        "选择要处理的计划日",
        event_ids,
        key=selected_key,
        format_func=lambda event_id: (
            str(event_by_id[event_id].get("scheduled_date") or "")
            + " · "
            + str(event_by_id[event_id].get("name") or event_by_id[event_id].get("code") or "")
            + "（"
            + str(event_by_id[event_id].get("code") or "")
            + "） · 计划 "
            + f"{float(event_by_id[event_id].get('planned_amount') or 0):,.2f} 元"
        ),
    )
    selected_event = event_by_id[selected_id]
    suffix = _dca_widget_suffix(selected_id)
    action = st.radio(
        "处理结果",
        ["确认已成交", "本次未执行"],
        horizontal=True,
        key="dca_confirm_action_" + suffix,
    )
    mode = "skip"
    if action == "确认已成交":
        mode = st.radio(
            "成交口径",
            ["按成交净值计算份额", "按确认份额反算净值"],
            horizontal=True,
            key="dca_confirm_mode_" + suffix,
        )

    draft_key = "dca_confirmation_draft"
    current_draft = st.session_state.get(draft_key)
    if current_draft and (
        current_draft.get("event_id") != selected_id
        or current_draft.get("action") != action
        or current_draft.get("mode") != mode
    ):
        st.session_state.pop(draft_key, None)
        current_draft = None

    try:
        scheduled_date = datetime.strptime(
            str(selected_event.get("scheduled_date")), "%Y-%m-%d",
        ).date()
    except (TypeError, ValueError):
        st.error("该定投事项的计划日期无效，已停止处理以保护账本。")
        return
    verify_key = "dca_confirm_verified_" + suffix + "_" + ("skip" if mode == "skip" else "trade")

    if action == "确认已成交":
        with st.form("dca_confirmation_preview_" + suffix + "_" + ("nav" if "净值" in mode else "shares")):
            input_cols = st.columns(2)
            with input_cols[0]:
                actual_date = st.date_input(
                    "实际成交日",
                    value=max(scheduled_date, datetime.now().date()),
                    min_value=scheduled_date,
                    max_value=datetime.now().date(),
                )
            with input_cols[1]:
                actual_amount = st.number_input(
                    "实际成交金额 (元)",
                    min_value=0.01,
                    value=float(selected_event.get("planned_amount") or 0.01),
                    step=10.0,
                    format="%.2f",
                )
            actual_nav = None
            actual_shares = None
            if "净值" in mode:
                actual_nav = st.number_input(
                    "实际成交净值",
                    min_value=0.0001,
                    value=1.0000,
                    step=0.0001,
                    format="%.4f",
                )
            else:
                actual_shares = st.number_input(
                    "交易平台确认份额",
                    min_value=0.0001,
                    value=1.0000,
                    step=0.0001,
                    format="%.4f",
                )
            note = st.text_input("备注（可选）", placeholder="例如：支付宝成交确认页已核对")
            preview_submitted = st.form_submit_button("生成影响预览", type="primary")

        if preview_submitted:
            preview = preview_dca_confirmation(
                manager,
                selected_id,
                actual_date=actual_date,
                actual_amount=actual_amount,
                actual_nav=actual_nav,
                actual_shares=actual_shares,
            )
            if preview.get("ok"):
                st.session_state[draft_key] = {
                    "event_id": selected_id,
                    "action": action,
                    "mode": mode,
                    "actual_date": preview["actual_date"],
                    "actual_amount": actual_amount,
                    "actual_nav": actual_nav,
                    "actual_shares": actual_shares,
                    "note": note,
                    "preview": preview,
                }
                st.session_state[verify_key] = False
                current_draft = st.session_state[draft_key]
            else:
                st.session_state.pop(draft_key, None)
                current_draft = None
                st.error("无法生成预览：" + str(preview.get("error") or "成交数据无效"))

        if current_draft:
            preview = current_draft["preview"]
            amount_delta = round(
                float(preview.get("actual_amount") or 0)
                - float(selected_event.get("planned_amount") or 0),
                2,
            )
            st.markdown("**写账影响预览**")
            st.code(
                "\n".join([
                    "计划日 / 实际成交日：" + str(selected_event.get("scheduled_date") or "") + " / " + str(preview.get("actual_date") or ""),
                    "计划金额 / 实际金额：" + f"{float(selected_event.get('planned_amount') or 0):,.2f} / {float(preview.get('actual_amount') or 0):,.2f} 元（差额 {amount_delta:+,.2f}）",
                    "成本：" + f"{float(preview.get('before_cost') or 0):,.2f} → {float(preview.get('after_cost') or 0):,.2f} 元",
                    "份额：" + f"{float(preview.get('before_shares') or 0):,.4f} → {float(preview.get('after_shares') or 0):,.4f}",
                    "平均成本净值：" + f"{float(preview.get('before_avg_nav') or 0):.4f} → {float(preview.get('after_avg_nav') or 0):.4f}",
                    "本次成交净值 / 份额：" + f"{float(preview.get('actual_nav') or 0):.4f} / {float(preview.get('actual_shares') or 0):.4f}",
                ]),
                language=None,
            )
            verified = st.checkbox(
                "我已按交易平台成交确认页核对日期、金额和净值/份额。",
                key=verify_key,
            )
            if st.button(
                "确认写入本地账本",
                type="primary",
                disabled=not verified,
                key="dca_confirm_commit_" + suffix,
            ):
                result = confirm_dca_event(
                    manager,
                    selected_id,
                    actual_date=current_draft["actual_date"],
                    actual_amount=current_draft["actual_amount"],
                    actual_nav=current_draft["actual_nav"],
                    actual_shares=current_draft["actual_shares"],
                    note=current_draft["note"],
                )
                if result.get("ok"):
                    st.session_state.pop(draft_key, None)
                    st.cache_data.clear()
                    queue_flash("success", "已确认成交并更新本地成本、份额及定投流水。")
                    st.rerun()
                else:
                    st.error("确认失败：" + str(result.get("error") or "事项状态已变化"))
    else:
        with st.form("dca_skip_preview_" + suffix):
            reason = st.text_input("未执行原因（可选）", placeholder="例如：本次暂停扣款")
            skip_preview_submitted = st.form_submit_button("生成未执行预览", type="primary")
        if skip_preview_submitted:
            st.session_state[draft_key] = {
                "event_id": selected_id,
                "action": action,
                "mode": mode,
                "reason": reason,
            }
            st.session_state[verify_key] = False
            current_draft = st.session_state[draft_key]

        if current_draft:
            st.info(
                "本次操作只把 " + str(selected_event.get("scheduled_date") or "")
                + " 标记为未执行；持仓成本、份额和成交流水均不会变化。"
            )
            verified = st.checkbox(
                "我确认该计划日没有发生实际扣款或成交。",
                key=verify_key,
            )
            if st.button(
                "确认标记本次未执行",
                type="primary",
                disabled=not verified,
                key="dca_skip_commit_" + suffix,
            ):
                result = skip_dca_event(manager, selected_id, reason=current_draft.get("reason", ""))
                if result.get("ok"):
                    st.session_state.pop(draft_key, None)
                    st.cache_data.clear()
                    queue_flash("success", "该计划日已标记为未执行，持仓账本未发生变化。")
                    st.rerun()
                else:
                    st.error("标记失败：" + str(result.get("error") or "事项状态已变化"))


def _render_portfolio_maintenance():
    open_holdings_snapshot = portfolio_manager.list_open_holdings()
    with st.expander("快速粘贴持仓（3 只起步）", expanded=not bool(open_holdings_snapshot)):
        st.caption(
            "每行一只：代码 市值 收益。例：`018229 10000 -500` 或 `000001,5000,200`。"
            "不会对接支付宝；只更新本地账本。"
        )
        paste_text = st.text_area(
            "粘贴持仓",
            height=120,
            key="quick_holdings_paste",
            placeholder="018229 10000 -500\n000001,5000,200",
        )
        if st.button("一键写入持仓", type="primary", key="quick_holdings_write"):
            from yaoniu_fund.ui.ux_helpers import parse_quick_holdings_text
            rows, errors = parse_quick_holdings_text(paste_text)
            for err in errors:
                st.warning(err)
            added = 0
            updated = 0
            skipped = []
            for row in rows:
                code = row["code"]
                name = row.get("name") or portfolio_manager.get_fund_name(code)
                amount = row["amount"]
                profit = row["profit"]
                existing = portfolio_manager.get_holding(code)
                if existing:
                    # Re-import style update via snapshot import for one row
                    summary = portfolio_manager.import_holding_snapshots(
                        [{"code": code, "name": name, "amount": amount, "profit": profit}],
                        mode="upsert",
                    )
                    updated += int(summary.get("updated") or 0)
                    added += int(summary.get("added") or 0)
                    skipped.extend(summary.get("skipped") or [])
                else:
                    ok = portfolio_manager.add_holding(code, name, amount, profit)
                    if ok:
                        added += 1
                    else:
                        skipped.append({"code": code, "reason": "写入失败"})
            st.cache_data.clear()
            feedback_message = f"持仓更新完成：新增 {added}，校准 {updated}。"
            if skipped:
                feedback_message += f" 另有 {len(skipped)} 行未写入，请重新核对。"
            queue_flash("success" if not skipped else "warning", feedback_message)
            if skipped:
                st.dataframe(pd.DataFrame(skipped), width="stretch", hide_index=True)
            st.rerun()

    with st.expander("定投计划", expanded=False):
        st.caption(
            "设置定投提醒。系统不会根据计划自动增加成本或份额；"
            "只有你确认实际执行后，才按本次净值写回本地账本。"
        )
        
        d0, d1, d2 = st.columns(3)
        with d0:
            dca_frequency = st.selectbox("定投频率", ["每日", "每周", "每月"], index=0, key="dca_freq")
        with d1:
            dca_code = st.text_input("定投基金代码 *", placeholder="例如: 000001", key="dca_code")
        with d2:
            dca_name = st.text_input("定投基金名称", placeholder="可选，自动查询", key="dca_name")
        
        if dca_frequency == "每周":
            weekday_names = ["周一", "周二", "周三", "周四", "周五"]
            dca_day_of_week = st.selectbox("定投日（周一至周五）", weekday_names, index=0, key="dca_weekday")
            day_of_week = weekday_names.index(dca_day_of_week)
            day_of_month = 1
        elif dca_frequency == "每月":
            dca_day_of_month = st.selectbox("定投日（1-31号）", list(range(1, 32)), index=0, key="dca_monthday")
            day_of_month = dca_day_of_month
            day_of_week = 1
        else:
            day_of_week = 1
            day_of_month = 1
        
        with st.form("dca_plan_form"):
            d3, d4 = st.columns(2)
            with d3:
                dca_amount = st.number_input("定投金额 (元)", min_value=1.0, value=10.0, step=1.0)
            with d4:
                dca_start = st.date_input("开始日期", value=datetime.now().date())
            
            dca_enabled = st.checkbox("启用定投", value=True)

            dca_submitted = st.form_submit_button("保存定投计划", type="primary")
            if dca_submitted:
                normalized_dca_code = str(dca_code or "").strip()
                if normalized_dca_code and not dca_name:
                    dca_name = portfolio_manager.get_fund_name(normalized_dca_code)
                frequency_map = {"每日": "daily", "每周": "weekly", "每月": "monthly"}
                frequency = frequency_map[dca_frequency]
                from yaoniu_fund.application.dca_confirmation_service import save_dca_plan

                result = save_dca_plan(
                    portfolio_manager,
                    normalized_dca_code,
                    dca_name,
                    dca_amount,
                    dca_start,
                    dca_enabled,
                    frequency,
                    day_of_week,
                    day_of_month,
                )
                feedback = build_dca_plan_save_feedback(
                    result,
                    code=normalized_dca_code,
                    frequency_label=dca_frequency,
                )
                if feedback.should_rerun:
                    queue_flash(feedback.level, feedback.message)
                    st.cache_data.clear()
                    st.rerun()
                else:
                    getattr(st, feedback.level)(feedback.message)

    open_pending = portfolio_manager.list_open_pending_orders()
    with st.expander("今天新买入（待确认）", expanded=bool(open_pending)):
        with st.form("pending_order_form"):
            st.caption("适合记录支付宝刚申购、尚未确认份额的基金；待确认期间不计算收益、不进入 AI 买卖判断。")
            p1, p2, p3, p4 = st.columns([1, 1, .8, .8])
            with p1:
                pending_code = st.text_input("基金代码 *", placeholder="例如: 018229", key="pending_order_code")
            with p2:
                pending_name = st.text_input("基金名称", placeholder="可选，自动查询", key="pending_order_name")
            with p3:
                pending_amount = st.number_input("申购金额 (元)", min_value=0.0, value=1000.0, step=100.0, key="pending_order_amount")
            with p4:
                pending_confirm_date = st.date_input(
                    "预计确认日",
                    value=datetime.now().date() + timedelta(days=3),
                    key="pending_order_confirm_date",
                )
            pending_note = st.text_input("备注", placeholder="例如：支付宝今日15点前申购", key="pending_order_note")
            if st.form_submit_button("记录待确认申购", type="primary") and pending_code:
                if not pending_name:
                    pending_name = portfolio_manager.get_fund_name(pending_code)
                saved = portfolio_manager.add_pending_order(
                    pending_code,
                    pending_name,
                    pending_amount,
                    expected_confirm_date=pending_confirm_date,
                    note=pending_note,
                )
                if saved:
                    st.cache_data.clear()
                    queue_flash(
                        "success",
                        "已记录待确认申购：" + pending_code + "，确认份额前不会计算收益。",
                    )
                    st.rerun()

        if open_pending:
            st.markdown("##### 待确认列表")
            rows = [{
                "基金": order.get("name", "") + "（" + order.get("code", "") + "）",
                "申购金额": order.get("amount", 0),
                "申购日": order.get("order_date", ""),
                "预计确认日": order.get("expected_confirm_date", ""),
                "备注": order.get("note", ""),
            } for order in open_pending]
            st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
            for idx, order in enumerate(open_pending):
                order_id = order.get("id", "")
                title = order.get("name", "") + "（" + order.get("code", "") + "）"
                with st.expander("处理：" + title, expanded=False):
                    st.caption("请按交易平台确认页填写实际确认日、真实金额与净值/份额，不会联网取最新净值。")
                    today = datetime.now().date()
                    try:
                        order_date = datetime.strptime(
                            str(order.get("order_date") or "")[:10], "%Y-%m-%d",
                        ).date()
                    except (TypeError, ValueError):
                        order_date = today
                    if order_date > today:
                        st.warning("该申购日晚于今天，暂不能确认为持仓。")
                        continue
                    try:
                        expected_date = datetime.strptime(
                            str(order.get("expected_confirm_date") or "")[:10], "%Y-%m-%d",
                        ).date()
                    except (TypeError, ValueError):
                        expected_date = today
                    confirmed_date = st.date_input(
                        "实际确认日",
                        value=min(max(expected_date, order_date), today),
                        min_value=order_date,
                        max_value=today,
                        key="confirm_pending_date_" + str(idx) + "_" + order_id,
                    )
                    amount = st.number_input(
                        "确认金额（成本口径）",
                        min_value=0.0,
                        value=float(order.get("amount", 0) or 0),
                        step=100.0,
                        key="confirm_pending_amount_" + str(idx) + "_" + order_id,
                    )
                    profit = st.number_input(
                        "确认时收益（通常为 0）",
                        value=0.0,
                        step=10.0,
                        key="confirm_pending_profit_" + str(idx) + "_" + order_id,
                        help="刚确认通常填 0；成本 = 确认金额 − 收益。",
                    )
                    fact_mode = st.radio(
                        "确认口径",
                        ["按确认净值计算份额", "按确认份额反算净值"],
                        horizontal=True,
                        key="confirm_pending_mode_" + str(idx) + "_" + order_id,
                    )
                    confirmed_nav = None
                    confirmed_shares = None
                    if fact_mode == "按确认净值计算份额":
                        confirmed_nav = st.number_input(
                            "确认净值",
                            min_value=0.0,
                            value=0.0,
                            step=0.0001,
                            format="%.4f",
                            key="confirm_pending_nav_" + str(idx) + "_" + order_id,
                        )
                    else:
                        confirmed_shares = st.number_input(
                            "确认份额",
                            min_value=0.0,
                            value=0.0,
                            step=0.0001,
                            format="%.4f",
                            key="confirm_pending_shares_" + str(idx) + "_" + order_id,
                        )
                    c1, c2 = st.columns(2)
                    with c1:
                        if st.button("确认为持仓", key="confirm_pending_" + str(idx) + "_" + order_id):
                            result = portfolio_manager.confirm_pending_order(
                                order_id,
                                amount,
                                profit,
                                confirmed_nav=confirmed_nav if confirmed_nav and confirmed_nav > 0 else None,
                                confirmed_shares=(
                                    confirmed_shares if confirmed_shares and confirmed_shares > 0 else None
                                ),
                                confirmed_date=confirmed_date,
                            )
                            if result is True or (isinstance(result, dict) and result.get("ok")):
                                st.cache_data.clear()
                                msg = "已转为正式持仓。"
                                if isinstance(result, dict) and result.get("transaction_id"):
                                    msg += " 交易编号 " + str(result.get("transaction_id"))
                                queue_flash("success", msg)
                                st.rerun()
                            else:
                                err = (
                                    result.get("error")
                                    if isinstance(result, dict)
                                    else "确认失败，请检查金额与净值/份额。"
                                )
                                st.warning(str(err))
                    with c2:
                        if st.button("删除待确认", key="delete_pending_" + str(idx) + "_" + order_id):
                            removed = portfolio_manager.remove_pending_order(order_id)
                            st.cache_data.clear()
                            queue_flash(
                                "success" if removed else "warning",
                                "已删除待确认申购。" if removed else "待确认申购未删除，可能已被其他操作处理。",
                            )
                            st.rerun()

    with st.expander("手动录入已有持仓", expanded=False):
        with st.form("add_holding_form"):
            st.caption("适合一次性录入支付宝已有持仓；定投请优先使用上方计划，不需要每天手动加。")
            col1, col2, col3, col4 = st.columns([1, 1, .8, .8])
            with col1:
                new_code = st.text_input("基金代码 *", placeholder="例如: 159519")
            with col2:
                new_name = st.text_input("基金名称", placeholder="可选，自动查询")
            with col3:
                new_amount = st.number_input("持有金额 (元)", min_value=0.0, value=10000.0, step=100.0)
            with col4:
                new_profit = st.number_input("持有收益 (元)", value=500.0, step=100.0,
                    help="正数表示赚钱，负数表示亏损")

            submitted = st.form_submit_button("添加持仓", type="primary")
            if submitted and new_code:
                if not new_name:
                    new_name = portfolio_manager.get_fund_name(new_code)
                success = portfolio_manager.add_holding(new_code, new_name, new_amount, new_profit)
                if success:
                    st.cache_data.clear()
                    queue_flash("success", "成功添加 " + new_code + " - " + new_name)
                    st.rerun()
                else:
                    st.error("基金 " + new_code + " 已存在!")

    with st.expander("导入/校准持仓", expanded=False):
        st.caption("上传 CSV 或 Excel 后先预览，再按最新净值校准成本和份额；不会删除未出现在文件里的原有持仓。")
        uploaded = st.file_uploader(
            "持仓文件",
            type=["csv", "xlsx", "xls"],
            key="holding_import_file",
            help="建议包含列：基金代码、基金名称、持有金额、持有收益。",
        )
        import_col1, import_col2 = st.columns([1, 2])
        with import_col1:
            import_mode_label = st.selectbox(
                "写入方式",
                ["新增并校准已有", "只新增不存在的基金", "只校准已有基金"],
                key="holding_import_mode",
            )
        with import_col2:
            st.caption("校准会保留已有定投计划和流水，只更新当前市值对应的成本、份额和基金名称。")

        if uploaded and st.button("预览导入结果", type="secondary", key="preview_holding_import"):
            try:
                import_df = read_holding_import_file(uploaded)
                rows_to_import, import_errors = extract_holding_import_rows(import_df)
                st.session_state["holding_import_rows"] = rows_to_import
                st.session_state["holding_import_errors"] = import_errors
            except Exception as exc:
                st.session_state["holding_import_rows"] = []
                st.session_state["holding_import_errors"] = [str(exc)]

        import_errors = st.session_state.get("holding_import_errors", [])
        if import_errors:
            for error in import_errors:
                st.warning(error)

        rows_to_import = st.session_state.get("holding_import_rows", [])
        if rows_to_import:
            preview_rows = []
            existing_codes = {str(h.get('code', '')).strip() for h in portfolio_manager.portfolio}
            for row in rows_to_import:
                amount = float(row.get("amount") or 0)
                profit = float(row.get("profit") or 0)
                preview_rows.append({
                    "基金代码": row.get("code", ""),
                    "基金名称": row.get("name", "") or portfolio_manager.get_fund_name(row.get("code", "")),
                    "持有金额": amount,
                    "持有收益": profit,
                    "估算成本": round(amount - profit, 2),
                    "状态": "校准已有" if row.get("code") in existing_codes else "新增",
                })
            st.dataframe(pd.DataFrame(preview_rows), width="stretch", hide_index=True)
            st.caption("确认后会按最新单位净值重新计算份额；如果数据源暂时取不到净值，该行会跳过并显示原因。")
            if st.button("确认导入/校准", type="primary", key="confirm_holding_import"):
                mode_map = {
                    "新增并校准已有": "upsert",
                    "只新增不存在的基金": "add_only",
                    "只校准已有基金": "update_only",
                }
                with st.spinner("正在按最新净值校准持仓..."):
                    summary = portfolio_manager.import_holding_snapshots(
                        rows_to_import,
                        mode=mode_map.get(import_mode_label, "upsert"),
                    )
                    st.cache_data.clear()
                message = "新增 " + str(summary.get("added", 0)) + " 只，校准 " + str(summary.get("updated", 0)) + " 只"
                skipped = summary.get("skipped", [])
                if skipped:
                    message += "，跳过 " + str(len(skipped)) + " 行"
                if skipped:
                    message += "；请重新核对未写入的行。"
                queue_flash("success" if not skipped else "warning", message)
                if skipped:
                    st.dataframe(pd.DataFrame(skipped), width="stretch", hide_index=True)
                st.session_state["holding_import_rows"] = []
                st.session_state["holding_import_errors"] = []
                st.rerun()

def _load_portfolio_context():
    @st.cache_data(ttl=60)
    def get_portfolio_data():
        return portfolio_manager.calculate_portfolio_value()

    progress = st.progress(0, text="正在加载持仓数据...")
    progress.progress(50, text="正在获取净值...")
    portfolio_value = get_portfolio_data()
    progress.progress(100, text="加载完成！")
    progress.empty()
    return portfolio_value


def _render_portfolio_empty_state():
    st.markdown(
        '<div class="portfolio-empty">'
        '<div class="portfolio-empty-title">还没有持仓</div>'
        '<div class="portfolio-empty-text">先在上方添加一只基金，系统就会生成持仓表、收益概览和组合诊断。</div>'
        '</div>',
        unsafe_allow_html=True,
    )


def _load_portfolio_snapshots():
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager

    return PortfolioSnapshotManager().list_snapshots()


def _build_portfolio_snapshot_diff(holdings, previous):
    from yaoniu_fund.ui.ux_helpers import build_snapshot_diff

    return build_snapshot_diff(holdings, previous)


def _render_dca_plan_management(dca_codes_with_plans):
    st.markdown("---")
    st.markdown("**管理定投计划**")
    st.caption("暂停或删除只影响未来排期；已经生成的待确认计划日和历史事项会继续保留。")
    manage_col1, manage_col2 = st.columns(2)
    with manage_col1:
        selected_dca_code = st.selectbox(
            "选择基金",
            dca_codes_with_plans,
            format_func=lambda code: code + " - " + next(
                (holding["name"] for holding in portfolio_manager.portfolio if holding["code"] == code),
                "",
            ),
            key="manage_dca_select",
        )
    with manage_col2:
        dca_action = st.selectbox("操作", ["切换启用/暂停", "删除定投计划"], key="dca_action_select")

    if not st.button("执行操作", type="secondary", key="execute_dca_action"):
        return
    if dca_action == "切换启用/暂停":
        holding = portfolio_manager.get_holding(selected_dca_code)
        if holding and isinstance(holding.get("dca_plan"), dict):
            current_status = holding["dca_plan"].get("enabled", True)
            if portfolio_manager.toggle_dca_plan(selected_dca_code, not current_status):
                queue_flash(
                    "success",
                    "已" + ("暂停" if current_status else "启用") + " " + selected_dca_code + " 的定投计划",
                )
                st.rerun()
            else:
                st.error("计划状态更新失败，账本未修改。")
    elif dca_action == "删除定投计划":
        if portfolio_manager.remove_dca_plan(selected_dca_code):
            queue_flash("success", "已删除未来定投排期；已生成的确认事项仍保留。")
            st.rerun()
        else:
            st.error("删除失败，账本未修改。")


def _remove_portfolio_holdings(remove_codes):
    removed_count = portfolio_manager.remove_holdings(list(remove_codes))
    st.cache_data.clear()
    if removed_count:
        return PortfolioActionResult(
            "success",
            "已删除 " + str(removed_count) + " 只基金",
            should_rerun=True,
        )
    return PortfolioActionResult(
        "warning",
        "未找到可删除的持仓，请刷新后重试",
        should_rerun=True,
    )


def _clear_all_portfolio_holdings():
    try:
        cleared = portfolio_manager.clear_all_holdings()
    except Exception as exc:
        if getattr(exc, "state_uncertain", False):
            return PortfolioActionResult(
                "error",
                "清空失败且自动回滚不完整，请停止继续写账并从备份核对：" + str(exc)[:160],
            )
        return PortfolioActionResult(
            "error",
            "清空失败，原持仓已保留；备份或写盘异常：" + str(exc)[:120],
        )
    st.cache_data.clear()
    return PortfolioActionResult(
        "success",
        "已清空 " + str(cleared) + " 只持仓，旧数据已备份为 portfolio.json.backup.json",
        should_rerun=True,
        reset_clear_confirmation=True,
    )


def _render_portfolio_content(portfolio_value):
    render_dca_confirmation_center(portfolio_manager)
    render_portfolio_overview(
        portfolio_value,
        holding_advisor=render_portfolio_holding_advisor,
        tag_loader=load_ai_holding_tags,
        snapshot_loader=_load_portfolio_snapshots,
        snapshot_diff_builder=_build_portfolio_snapshot_diff,
    )
    holdings = portfolio_value.get('holdings', [])
    dca_history = build_dca_history_view(portfolio_manager.portfolio)
    render_dca_history(dca_history, manage_plans=_render_dca_plan_management)
    render_portfolio_management(
        holdings,
        {
            "remove_holdings": _remove_portfolio_holdings,
            "clear_all_holdings": _clear_all_portfolio_holdings,
        },
    )

    def render_local_facts_configuration():
        render_risk_budget_discipline(holdings, portfolio_value["total_value"])
        render_sell_discipline(holdings)

    def render_local_facts_content(configuration):
        total_value = portfolio_value['total_value']
        analysis = render_portfolio_structure_facts(
            portfolio_manager.get_portfolio_allocation,
            lambda: portfolio_analyzer.analyze_portfolio(holdings, total_value),
        )

        if analysis:
            from yaoniu_fund.domain.portfolio_rebalancer import TARGET_PROFILES, build_rebalance_plan
            from yaoniu_fund.domain.rebalance_execution import build_risk_budget, build_execution_checklist
            rebalance_plan = render_rebalance_risk_facts(
                TARGET_PROFILES,
                lambda profile, min_trade_amount: build_rebalance_plan(
                    holdings,
                    total_value,
                    profile=profile,
                    min_trade_amount=min_trade_amount,
                ),
                lambda profile: build_risk_budget(
                    holdings,
                    total_value,
                    profile=profile,
                ),
                configuration,
            )
            render_portfolio_followup_facts({
                "opportunity_radar": lambda: render_opportunity_radar(holdings, total_value),
                "pre_action_checklist": lambda: render_pre_action_checklist(holdings, portfolio_value),
                "execution_checklist": lambda batches: build_execution_checklist(
                    rebalance_plan,
                    holdings,
                    total_value=total_value,
                    batches=batches,
                ),
            })

            def explain_portfolio_structure(clean_analysis):
                from yaoniu_fund.infrastructure.providers.ai_provider import AIConfigManager, get_ai_portfolio_explanation
                return get_ai_portfolio_explanation(
                    portfolio_analysis=clean_analysis,
                    config=AIConfigManager().load(),
                    holdings=holdings,
                )

            render_portfolio_ai_explanation(analysis, explain_portfolio_structure)

    render_portfolio_facts_workspace(
        {
            "conflict_banner": render_local_conflict_banner,
            "capital_allocation": lambda: render_capital_allocation_assistant(
                holdings,
                portfolio_value,
            ),
            "content": render_local_facts_content,
            "configuration": render_local_facts_configuration,
        },
        ui_on,
    )


def show_portfolio():
    render_portfolio_workspace(
        {
            "maintenance": _render_portfolio_maintenance,
            "load_context": _load_portfolio_context,
            "empty_state": _render_portfolio_empty_state,
            "content": _render_portfolio_content,
        },
        ui_on,
    )


def show_fund_analyzer():
    render_section_header(
        "买入前判断",
        "输入基金代码后，系统先生成 AI 买入判断，再把归因、净值统计和走势放到下方详情。",
        "SINGLE FUND",
    )

    col1, col2 = st.columns([3, 1])
    with col1:
        if st.session_state.get("fund_research_prefill_code"):
            st.session_state["fund_research_code_input"] = str(
                st.session_state.pop("fund_research_prefill_code")
            ).strip()
        fund_code = st.text_input(
            "基金代码",
            placeholder="请输入6位基金代码",
            key="fund_research_code_input",
        )
    with col2:
        st.write("")
        st.write("")
        analyze_btn = st.button("开始分析", type="primary")

    advisor_q1, advisor_q2 = st.columns([1, 1])
    with advisor_q1:
        research_advisor_preset = st.selectbox(
            "AI 决策问题",
            [
                "结合我的持仓，我能不能买入这只基金？",
                "这只基金适合定投吗？",
                "如果我已经持有，要不要加仓？",
                "这只基金适合替换我现有持仓吗？",
            ],
            key="fund_research_advisor_preset",
        )
    with advisor_q2:
        research_advisor_custom = st.text_input(
            "自定义决策问题",
            placeholder="例如：我现在组合里海外基金很多，还能不能买它？",
            key="fund_research_advisor_custom",
        )
    research_advisor_question = research_advisor_custom.strip() or research_advisor_preset
    # News and fund flow are always enabled for fund research.
    if st.session_state.get("fund_decision_plan_payload"):
        render_decision_plan_save(st.session_state.get("fund_decision_plan_payload"), "fund")

    if analyze_btn and fund_code:
        with st.spinner('正在分析...'):
            result = fund_analyzer.analyze(fund_code)

        if result:
            st.markdown("---")
            # Local multi-signal / composite scoring algorithms are disabled for AI-only product.
            signal_analysis = {}

            portfolio_value = portfolio_manager.calculate_portfolio_value()
            existing_holding = portfolio_manager.get_holding(fund_code)
            planned_amount = 0 if existing_holding else max(10000, portfolio_value.get('total_value', 0) * 0.05)
            portfolio_risk = portfolio_risk_manager.evaluate(
                fund_code,
                result.get('name', fund_code),
                portfolio_value,
                candidate_analysis=result,
                planned_amount=planned_amount,
            )
            from yaoniu_fund.infrastructure.providers.ai_provider import AIConfigManager
            st.markdown("### AI 买入决策助理（主结论）")
            st.info(
                "能不能买、怎么买只由远程 AI 判断。"
                "本产品已关闭本地综合评分 / 多信号买卖算法；下方仅保留净值统计与账本事实。"
            )
            with st.spinner("正在结合现有持仓请求远程 AI..."):
                import importlib
                from yaoniu_fund.infrastructure.providers import ai_provider

                ai_provider = importlib.reload(ai_provider)
                holding_detail = next(
                    (item for item in portfolio_value.get('holdings', []) if item.get('code') == fund_code),
                    None,
                )
                total_value_for_weight = float(portfolio_value.get('total_value') or 0)
                if holding_detail:
                    holding_for_context = dict(holding_detail)
                    holding_amount = float(holding_for_context.get('amount') or 0)
                    holding_for_context['portfolio_weight_pct'] = round(
                        holding_amount / total_value_for_weight * 100,
                        2,
                    ) if total_value_for_weight > 0 else 0
                    raw_holding = portfolio_manager.get_holding(fund_code) or {}
                else:
                    holding_for_context = {
                        "code": fund_code,
                        "name": result.get('name', fund_code),
                        "amount": 0,
                        "cost": 0,
                        "profit": 0,
                        "profit_pct": 0,
                        "current_nav": 0,
                        "portfolio_weight_pct": 0,
                    }
                    raw_holding = {}

                # Always fetch fund flow + earnings for top holding.
                from yaoniu_fund.infrastructure.providers.earnings_report import get_earnings_report
                from yaoniu_fund.infrastructure.providers.fund_flow import (
                    get_individual_fund_flow,
                    get_market_fund_flow,
                )

                research_fund_flow = get_market_fund_flow()
                top_holdings = (result.get('holdings_analysis') or {}).get('top5') or []
                extra = []
                if top_holdings:
                    stock_code = str(top_holdings[0].get('code', '')).strip()
                    stock_name = str(top_holdings[0].get('name', '')).strip()
                    if stock_code.isdigit() and len(stock_code) == 6:
                        mkt = "sh" if stock_code.startswith("6") else "sz"
                        try:
                            indiv = get_individual_fund_flow(stock_code, mkt)
                            if indiv.get("available"):
                                extra.append("重仓股" + stock_name + "：" + indiv["headline"])
                        except Exception:
                            pass
                        try:
                            earn = get_earnings_report(stock_code)
                            if earn.get("available"):
                                extra.append("重仓股" + stock_name + " 业绩：" + earn["headline"])
                        except Exception:
                            pass
                if extra and research_fund_flow.get("available"):
                    research_fund_flow = dict(research_fund_flow)
                    research_fund_flow["headline"] = research_fund_flow.get("headline", "") + " " + " ".join(extra)
                elif extra:
                    research_fund_flow = {"available": True, "headline": " ".join(extra)}

                from yaoniu_fund.application.analysis.market_attribution import get_market_attribution

                market_attribution = get_market_attribution(
                    result.get('name', fund_code),
                    fund_code,
                    holding_for_context,
                    holdings_analysis=result.get('holdings_analysis'),
                    market_fund_flow=research_fund_flow,
                )
                from yaoniu_fund.application.analysis.valuation_heat import get_valuation_heat

                valuation_heat = get_valuation_heat(
                    result.get('name', fund_code),
                    fund_code,
                    themes=market_attribution.get('themes'),
                    sentiment_provider=enhanced_analyzer.tech_analyzer.get_market_sentiment,
                    valuation_provider=enhanced_analyzer.tech_analyzer.get_valuation_percentile,
                )

                news_key = "news_attribution_" + fund_code
                news_attribution = st.session_state.get(news_key) or {}
                from yaoniu_fund.application.analysis.news_attribution import get_news_attribution

                news_attribution = get_news_attribution(
                    result.get('name', fund_code),
                    fund_code,
                    market_attribution=market_attribution,
                    holdings_analysis=result.get('holdings_analysis'),
                    ai_config=AIConfigManager().load(),
                    tag_direction=True,
                )
                st.session_state[news_key] = news_attribution
                data_scope = "当前回答基于基金研究页分析结果、你的现有组合、组合风险约束、计划买入金额、主要指数/主题归因、市场估值热度、大盘资金流向和相关新闻事件"
                if news_attribution.get("available"):
                    data_scope += "，已纳入新闻利好/利空判断"
                data_scope += "。"
                data_quality = build_current_decision_quality(
                    portfolio_value=portfolio_value,
                    fund_analysis=result,
                    market_attribution=market_attribution,
                    valuation_heat=valuation_heat,
                    news_attribution=news_attribution,
                )
                fund_advice = ai_provider.get_ai_holding_decision_advice(
                    holding_context={
                        "advice_style": get_current_advice_style(),
                        "holding": holding_for_context,
                        "dca_plan": raw_holding.get('dca_plan') or {},
                        "portfolio_summary": {
                            "total_cost": portfolio_value.get('total_cost', 0),
                            "total_value": portfolio_value.get('total_value', 0),
                            "total_profit": portfolio_value.get('total_profit', 0),
                            "total_profit_pct": portfolio_value.get('total_profit_pct', 0),
                            "daily_profit": portfolio_value.get('daily_profit', 0),
                            "daily_profit_pct": portfolio_value.get('daily_profit_pct', 0),
                            "holding_count": len(portfolio_value.get('holdings', [])),
                            "planned_amount": planned_amount,
                        },
                        "fund_analysis": result,
                        "signal_analysis": signal_analysis,
                        "portfolio_risk": portfolio_risk,
                        "market_attribution": market_attribution,
                        "valuation_heat": valuation_heat,
                        "news_attribution": news_attribution,
                        "data_quality": data_quality,
                        "data_scope": data_scope,
                    },
                    question=research_advisor_question,
                    config=ai_provider.AIConfigManager().load(),
                )
                fund_advice["title"] = "AI 买入决策助理"
                fund_advisor_context = {
                    "advice_style": get_current_advice_style(),
                    "holding": holding_for_context,
                    "dca_plan": raw_holding.get('dca_plan') or {},
                    "portfolio_summary": {
                        "total_cost": portfolio_value.get('total_cost', 0),
                        "total_value": portfolio_value.get('total_value', 0),
                        "total_profit": portfolio_value.get('total_profit', 0),
                        "total_profit_pct": portfolio_value.get('total_profit_pct', 0),
                        "daily_profit": portfolio_value.get('daily_profit', 0),
                        "daily_profit_pct": portfolio_value.get('daily_profit_pct', 0),
                        "holding_count": len(portfolio_value.get('holdings', [])),
                        "planned_amount": planned_amount,
                    },
                    "fund_analysis": result,
                    "signal_analysis": signal_analysis,
                    "portfolio_risk": portfolio_risk,
                    "market_attribution": market_attribution,
                    "valuation_heat": valuation_heat,
                    "news_attribution": news_attribution,
                    "data_quality": data_quality,
                    "data_scope": data_scope,
                    **_gather_extended_advisor_context(fund_code),
                }
                st.session_state["fund_decision_plan_payload"] = {
                    "advice": fund_advice,
                    "holding_context": fund_advisor_context,
                    "question": research_advisor_question,
                }
            # AI conclusion first (always above local numbers)
            render_holding_decision_advice(fund_advice)
            render_decision_plan_save(st.session_state.get("fund_decision_plan_payload"), "fund")
            analysis_history.add_record(
                fund_result=result,
                signal_analysis=signal_analysis,
                portfolio_risk=portfolio_risk,
                final_decision={"action": "AI决策中", "allocation": "本地不生成最终买卖结论"},
                existing_holding=bool(existing_holding),
                planned_amount=planned_amount,
                ai_explanation={"summary": fund_advice.get("summary", "")},
            )

            with st.expander("净值与持仓事实（默认折叠 · 无本地评分算法）", expanded=False):
                render_local_conflict_banner()
                c1, c2, c3, c4 = st.columns(4)
                with c1:
                    ret = result.get('annual_return') or 0
                    cc = "positive" if ret > 0 else "negative"
                    st.markdown(
                        '<div class="metric-card"><div class="metric-label">年化收益（统计）</div>'
                        '<div class="metric-value ' + cc + '">' + f"{ret:.2%}" + '</div></div>',
                        unsafe_allow_html=True,
                    )
                with c2:
                    dd = result.get('max_drawdown') or 0
                    st.markdown(
                        '<div class="metric-card"><div class="metric-label">最大回撤（统计）</div>'
                        '<div class="metric-value negative">' + f"{dd:.2%}" + '</div></div>',
                        unsafe_allow_html=True,
                    )
                with c3:
                    sharpe = result.get('sharpe') or 0
                    cc = "positive" if sharpe > 1 else "negative"
                    st.markdown(
                        '<div class="metric-card"><div class="metric-label">夏普（统计）</div>'
                        '<div class="metric-value ' + cc + '">' + f"{sharpe:.2f}" + '</div></div>',
                        unsafe_allow_html=True,
                    )
                with c4:
                    path = result.get('path_summary') or {}
                    r20 = path.get('return_20d')
                    r20_text = f"{float(r20):.2%}" if r20 is not None else "N/A"
                    st.markdown(
                        '<div class="metric-card"><div class="metric-label">近20日收益</div>'
                        '<div class="metric-value">' + r20_text + '</div></div>',
                        unsafe_allow_html=True,
                    )

                render_market_attribution(fund_advisor_context.get("market_attribution"))
                render_news_attribution(fund_advisor_context.get("news_attribution"))
                render_valuation_heat(fund_advisor_context.get("valuation_heat"))
                st.caption("集中度算术：单只占比 / 同类占比 / 相关性（非买卖结论）")
                st.write(
                    "单只预计占比 "
                    + str(portfolio_risk.get("max_single_pct", "N/A"))
                    + "% · 同类 "
                    + str(portfolio_risk.get("same_category_pct", "N/A"))
                    + "% · 上限 "
                    + str(portfolio_risk.get("position_limit_pct", "N/A"))
                    + "%"
                )

                dd = result.get('drawdown_analysis')
                if dd:
                    st.markdown("**回撤事实:**")
                    st.write(
                        "  当前回撤: " + str(dd.get('current_drawdown', dd.get('drawdown', 'N/A')))
                        + " | 深度描述: " + str(dd.get('depth', 'N/A'))
                    )

                risk = result.get('risk_analysis')
                if risk:
                    st.markdown("**风险分析:**")
                    st.write(
                        "  风险等级: " + risk.get('risk_level', 'N/A')
                        + " | 年化波动率: " + f"{risk.get('annual_volatility', 0):.1%}"
                        + " | 最大回撤: " + f"{risk.get('max_drawdown', 0):.1%}"
                    )

                holdings_detail = result.get('holdings_analysis')
                if holdings_detail:
                    st.markdown("**重仓分析:**")
                    st.write(
                        "  集中度: " + holdings_detail.get('concentration', 'N/A')
                        + " | 前10大持仓占比: " + str(holdings_detail.get('top10_pct', 0)) + "%"
                        + " | 分散度: " + holdings_detail.get('diversification', 'N/A')
                    )
                    if holdings_detail.get('industry_count'):
                        st.write("  行业分布: " + str(holdings_detail.get('industry_count', {})))
                    if holdings_detail.get('top5'):
                        st.write("  前5大重仓:")
                        for h in holdings_detail['top5']:
                            st.write(
                                "    " + h['name'] + " (" + h['code'] + ") " + str(h['pct']) + "%"
                            )
                    if holdings_detail.get('top5_analysis'):
                        st.write("  重仓股行情（价格事实，无本地评分）:")
                        for s in holdings_detail['top5_analysis']:
                            st.write(
                                "    " + s['symbol'] + ": 价格" + str(round(s['price'], 2))
                                + ", 涨跌" + str(round(s['change_pct'], 2)) + "%"
                                + ", 动量20d" + str(round(s['momentum_20d'], 2)) + "%"
                            )

                factor = result.get('factor_analysis')
                if factor:
                    st.markdown("**动量路径（统计）:**")
                    st.write(
                        "  1月动量: " + f"{factor.get('momentum_1m', 0):.2%}"
                        + " | 3月动量: " + f"{factor.get('momentum_3m', 0):.2%}"
                        + " | 6月动量: " + f"{factor.get('momentum_6m', 0):.2%}"
                    )

                liquidity = result.get('liquidity_analysis')
                if liquidity:
                    st.markdown("**波动事实:**")
                    st.write(
                        "  日均波动: " + f"{liquidity.get('avg_daily_range', 0):.2%}"
                    )

                sentiment = result.get('sentiment_analysis')
                if sentiment:
                    st.markdown("**市场读数:**")
                    st.write(
                        "  市场情绪分位: " + str(sentiment.get('score', 50)) + "/100"
                        + " | 5日动量: " + f"{sentiment.get('momentum_5d', 0):.2%}"
                        + " | 20日动量: " + f"{sentiment.get('momentum_20d', 0):.2%}"
                    )

                st.markdown("**净值统计摘要（无本地评分/技术总信号）:**")
                st.write(
                    "  年化收益: " + f"{result.get('annual_return', 0):.2%}"
                    + " | 最大回撤: " + f"{result.get('max_drawdown', 0):.2%}"
                    + " | 夏普: " + str(result.get('sharpe', 'N/A'))
                )
                path = result.get("path_summary") or {}
                st.write(
                    "  近5/20/60日: "
                    + str(path.get("return_5d", "N/A"))
                    + " / " + str(path.get("return_20d", "N/A"))
                    + " / " + str(path.get("return_60d", "N/A"))
                    + " | 距高点: " + str(path.get("from_high_pct", "N/A"))
                )
                st.caption("操作结论请只看本页 AI 买入决策助理或“今天”页决策单。本地算法已关闭。")

                st.markdown("### 净值走势")
                import time
                df_nav = None
                for attempt in range(3):
                    try:
                        if attempt > 0:
                            time.sleep(2)
                        df_nav = ak.fund_open_fund_info_em(symbol=fund_code, indicator='单位净值走势')
                        break
                    except Exception:
                        pass
                try:
                    if df_nav is not None and not df_nav.empty:
                        df_nav['净值日期'] = pd.to_datetime(df_nav['净值日期'])
                        nav_column = '累计净值' if '累计净值' in df_nav.columns else '单位净值'
                        nav = df_nav[nav_column].astype(float)

                        fig = go.Figure()
                        fig.add_trace(go.Scatter(
                            x=df_nav['净值日期'],
                            y=nav,
                            mode='lines',
                            name='净值',
                            line=dict(color='#667eea', width=2),
                            fill='tozeroy',
                            fillcolor='rgba(102, 126, 234, 0.2)'
                        ))
                        fig.update_layout(
                            paper_bgcolor='rgba(0,0,0,0)',
                            plot_bgcolor='rgba(0,0,0,0)',
                            xaxis=dict(gridcolor='#e2e8f0', color='#334155'),
                            yaxis=dict(gridcolor='#e2e8f0', color='#334155'),
                            showlegend=False,
                            height=400,
                            margin=dict(l=40, r=40, t=20, b=40),
                            font=dict(color='#334155')
                        )
                        st.plotly_chart(fig, use_container_width=True)
                except Exception as e:
                    st.error("获取数据失败: " + str(e))

        elif fund_code:
            st.error("无法找到基金 " + fund_code)

    render_analysis_history_panel(analysis_history)


def show_personal_watchlist():
    """Personal observation list — the only 'find a fund' entry for solo use."""
    from yaoniu_fund.application.valuation_tracker import ValuationTracker
    from yaoniu_fund.ui.ux_helpers import parse_watch_codes_text

    st.markdown("### 观察列表（个人）")
    st.caption(
        "只存你想盯的代码，不做本地打分排序。"
        "加入后会出现在“今天”页决策事实包（可被 AI 建议 watch/buy_new）；"
        "深度判断请到「单只分析」问 AI。"
    )
    tracker = ValuationTracker()
    with st.form("watchlist_add_form"):
        paste = st.text_area(
            "粘贴基金代码（每行一个，可附名称）",
            placeholder="018229\n000001 华夏成长\n110022",
            height=100,
            key="watchlist_paste",
        )
        reason = st.selectbox(
            "加入原因",
            ["个人观察", "回撤观察", "定投候选", "替换持仓", "行业机会", "其他"],
            key="watchlist_reason",
        )
        note = st.text_input("备注（可选）", key="watchlist_note", placeholder="例如：等回调再问 AI")
        use_target = st.checkbox("设置目标价格分位", value=False, key="watchlist_use_target")
        target_percentile = st.number_input(
            "目标价格分位 (%)",
            min_value=0.0,
            max_value=100.0,
            value=40.0,
            step=5.0,
            disabled=not use_target,
            key="watchlist_target_percentile",
        )
        add_watchlist = st.form_submit_button("加入观察列表", type="primary")
    if add_watchlist:
        rows, errors = parse_watch_codes_text(paste)
        for e in errors:
            st.warning(e)
        added = 0
        for row in rows:
            name = row.get("name") or ""
            if not name:
                try:
                    name = fund_analyzer.get_fund_name(row["code"]) or row["code"]
                except Exception:
                    name = row["code"]
            if tracker.add_watch_code(
                row["code"],
                name=name,
                reason=reason,
                note=note,
                target_percentile=target_percentile if use_target else None,
            ):
                added += 1
        if added:
            queue_flash("success", f"已加入 {added} 只到观察列表。")
            st.rerun()

    items = tracker.list_watch_items()
    if not items:
        st.info("观察列表为空。粘贴代码加入后，“今天”页决策会带上它们。")
        return
    st.markdown(f"**当前观察 {len(items)} 只**")
    table = []
    for it in items:
        table.append({
            "代码": it["code"],
            "名称": it["name"],
            "原因": it.get("reason") or "",
            "目标分位": it.get("target_percentile") if it.get("target_percentile") is not None else "—",
            "备注": (it.get("note") or "")[:40],
            "更新": str(it.get("updated_at") or "")[:16],
        })
    st.dataframe(pd.DataFrame(table), width="stretch", hide_index=True)
    for it in items:
        c1, c2, c3 = st.columns([3, 1, 1])
        with c1:
            st.write(f"{it['name']}（{it['code']}）")
        with c2:
            if st.button("去单只分析", key=f"watch_goto_{it['code']}"):
                st.session_state["fund_research_prefill_code"] = it["code"]
                request_navigation(
                    "基金研究",
                    workspace_target_key=RESEARCH_TARGET_TAB_KEY,
                    subpage="单只分析",
                )
        with c3:
            if st.button("移除", key=f"watch_del_{it['code']}"):
                tracker.remove_watched_fund(it["code"])
                queue_flash("success", "已从观察列表移除 " + it["name"] + "。")
                st.rerun()


def show_fund_compare():
    """基金对比 — NAV statistics only, not local scoring algorithms."""
    st.markdown("### 基金对比（净值统计）")
    st.caption(
        "仅对比年化/回撤/夏普等净值统计，不再展示本地综合评分。"
        "能不能买请到「单只分析」问远程 AI。"
    )

    col1, col2 = st.columns(2)
    with col1:
        fund1 = st.text_input("基金代码1", placeholder="例如: 018229")
    with col2:
        fund2 = st.text_input("基金代码2", placeholder="例如: 000002")
    
    if st.button("开始对比", type="primary") and fund1 and fund2:
        with st.spinner("正在分析..."):
            result1 = fund_analyzer.analyze(fund1)
            result2 = fund_analyzer.analyze(fund2)
        
        if result1 and result2:
            st.markdown("---")
            
            # 对比表格
            metrics = [
                ("基金名称", result1['name'], result2['name']),
                ("年化收益", f"{result1['annual_return']:.2%}", f"{result2['annual_return']:.2%}"),
                ("最大回撤", f"{result1['max_drawdown']:.2%}", f"{result2['max_drawdown']:.2%}"),
                ("夏普比率", f"{result1['sharpe']:.2f}", f"{result2['sharpe']:.2f}"),
                ("索提诺比率", f"{result1['sortino']:.2f}", f"{result2['sortino']:.2f}"),
                ("卡玛比率", f"{result1['calmar']:.2f}", f"{result2['calmar']:.2f}"),
                ("胜率", f"{result1['win_rate']:.1f}%", f"{result2['win_rate']:.1f}%"),
            ]
            
            # 构建HTML表格（数值高低色标仅便于对照，不是买卖推荐）
            rows = ""
            for label, v1, v2 in metrics:
                if label in ["年化收益", "夏普比率", "索提诺比率", "卡玛比率", "胜率"]:
                    try:
                        n1 = float(v1.replace('%', '').replace('分', '').split('(')[0])
                        n2 = float(v2.replace('%', '').replace('分', '').split('(')[0])
                        win1 = '#dc2626' if n1 > n2 else ('#16a34a' if n1 < n2 else '#64748b')
                        win2 = '#dc2626' if n2 > n1 else ('#16a34a' if n2 < n1 else '#64748b')
                    except (TypeError, ValueError):
                        win1 = '#64748b'
                        win2 = '#64748b'
                elif label == "最大回撤":
                    try:
                        n1 = float(v1.replace('%', ''))
                        n2 = float(v2.replace('%', ''))
                        win1 = '#dc2626' if abs(n1) < abs(n2) else ('#16a34a' if abs(n1) > abs(n2) else '#64748b')
                        win2 = '#dc2626' if abs(n2) < abs(n1) else ('#16a34a' if abs(n2) > abs(n1) else '#64748b')
                    except (TypeError, ValueError):
                        win1 = '#64748b'
                        win2 = '#64748b'
                else:
                    win1 = '#64748b'
                    win2 = '#64748b'
                
                rows += (
                    '<tr>'
                    '<td style="padding:12px;border-bottom:1px solid #e2e8f0;font-weight:600;color:#334155;">' + esc(label) + '</td>'
                    '<td style="padding:12px;border-bottom:1px solid #e2e8f0;text-align:center;color:' + win1 + ';">' + esc(v1) + '</td>'
                    '<td style="padding:12px;border-bottom:1px solid #e2e8f0;text-align:center;color:' + win2 + ';">' + esc(v2) + '</td>'
                    '</tr>'
                )
            
            table_html = (
                '<table style="width:100%;border-collapse:collapse;background:#ffffff;border-radius:8px;overflow:hidden;box-shadow:0 1px 2px rgba(24,34,48,0.04);">'
                '<thead><tr style="background:#f8fafc;">'
                '<th style="padding:12px;text-align:left;color:#64748b;font-weight:600;">指标</th>'
                '<th style="padding:12px;text-align:center;color:#64748b;font-weight:600;">' + esc(fund1) + '</th>'
                '<th style="padding:12px;text-align:center;color:#64748b;font-weight:600;">' + esc(fund2) + '</th>'
                '</tr></thead>'
                '<tbody>' + rows + '</tbody></table>'
            )
            st.markdown(table_html, unsafe_allow_html=True)
            
            # 净值走势对比
            st.markdown("---")
            st.markdown("### 净值走势对比")
            
            nav1 = fund_analyzer.get_nav(fund1)
            nav2 = fund_analyzer.get_nav(fund2)
            
            if nav1 is not None and len(nav1) > 0 and nav2 is not None and len(nav2) > 0:
                nav1_plot = pd.Series(nav1).dropna()
                nav2_plot = pd.Series(nav2).dropna()
                fig = go.Figure()
                fig.add_trace(go.Scatter(x=nav1_plot.index, y=nav1_plot.values, name=fund1, line=dict(color='#667eea', width=2)))
                fig.add_trace(go.Scatter(x=nav2_plot.index, y=nav2_plot.values, name=fund2, line=dict(color='#f59e0b', width=2)))
                fig.update_layout(
                    paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
                    xaxis=dict(gridcolor='#e2e8f0', color='#334155'),
                    yaxis=dict(gridcolor='#e2e8f0', color='#334155'),
                    height=400, margin=dict(l=40, r=40, t=20, b=40),
                    font=dict(color='#334155')
                )
                st.plotly_chart(fig, use_container_width=True)
        else:
            st.error("无法获取基金数据，请检查代码是否正确")
    else:
        st.info("请输入两只基金的代码进行对比")


def show_dca_calculator():
    """定投计算器"""
    st.markdown("### 定投计算器")
    
    col1, col2 = st.columns(2)
    with col1:
        fund_code = st.text_input("基金代码", placeholder="例如: 018229")
    with col2:
        monthly_amount = st.number_input("每月定投金额(元)", min_value=100, value=1000, step=100)
    
    col1, col2, col3 = st.columns(3)
    with col1:
        years = st.number_input("定投年限", min_value=1, max_value=30, value=5)
    with col2:
        expected_return = st.number_input("预期年化收益率(%)", min_value=0.0, max_value=50.0, value=10.0, step=0.5)
    with col3:
        st.write("")
        st.write("")
        calc_btn = st.button("计算", type="primary")
    
    if calc_btn and fund_code:
        # 获取基金实际数据
        with st.spinner("获取基金数据..."):
            result = fund_analyzer.analyze(fund_code)
        
        if result:
            actual_return = result['annual_return'] * 100
            st.info("基金实际年化收益: " + f"{actual_return:.2f}%")
        
        # 计算定投收益
        monthly_rate = expected_return / 100 / 12
        months = years * 12
        
        # 定投终值公式
        if monthly_rate > 0:
            future_value = monthly_amount * ((1 + monthly_rate) ** months - 1) / monthly_rate
        else:
            future_value = monthly_amount * months
        
        total_invested = monthly_amount * months
        total_profit = future_value - total_invested
        profit_rate = total_profit / total_invested * 100
        
        st.markdown("---")
        st.markdown("### 定投结果")
        
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            st.metric("总投入", f"{total_invested:,.0f} 元")
        with c2:
            st.metric("最终价值", f"{future_value:,.0f} 元")
        with c3:
            st.metric("总收益", f"{total_profit:,.0f} 元")
        with c4:
            st.metric("收益率", f"{profit_rate:.2f}%")
        
        # 每年增长图表
        st.markdown("---")
        st.markdown("### 资产增长曲线")
        
        years_list = list(range(years + 1))
        values = []
        invested = []
        for y in years_list:
            m = y * 12
            if monthly_rate > 0:
                v = monthly_amount * ((1 + monthly_rate) ** m - 1) / monthly_rate
            else:
                v = monthly_amount * m
            values.append(v)
            invested.append(monthly_amount * m)
        
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=years_list, y=invested, name='累计投入', fill='tozeroy', fillcolor='rgba(102,126,234,0.2)', line=dict(color='#667eea')))
        fig.add_trace(go.Scatter(x=years_list, y=values, name='资产价值', fill='tozeroy', fillcolor='rgba(74,222,128,0.2)', line=dict(color='#22c55e')))
        fig.update_layout(
            paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
            xaxis=dict(gridcolor='#e2e8f0', color='#334155', title='年'),
            yaxis=dict(gridcolor='#e2e8f0', color='#334155', title='金额(元)'),
            height=400, margin=dict(l=40, r=40, t=20, b=40),
            font=dict(color='#334155')
        )
        st.plotly_chart(fig, use_container_width=True)
    
    elif calc_btn:
        st.warning("请输入基金代码")

    st.markdown("---")
    st.markdown("### 历史定投情景模拟")
    st.caption("按历史单位净值模拟固定金额投入，用来观察收益路径和回撤，不代表未来表现。")

    from yaoniu_fund.domain.dca_backtester import FREQUENCY_LABELS, run_dca_backtest

    b1, b2, b3, b4 = st.columns([1, 1, 1, 1])
    with b1:
        backtest_code = st.text_input("模拟基金代码", value=fund_code if fund_code else "", placeholder="例如: 018229", key="dca_backtest_code")
    with b2:
        backtest_amount = st.number_input("每次投入(元)", min_value=10.0, value=float(monthly_amount), step=100.0, key="dca_backtest_amount")
    with b3:
        frequency_label = st.selectbox("投入频率", ["每月", "每周", "每日"], key="dca_backtest_frequency")
    with b4:
        backtest_years = st.number_input("回看年限", min_value=1, max_value=10, value=min(int(years), 5), key="dca_backtest_years")

    if st.button("开始历史模拟", type="primary", key="run_dca_backtest"):
        if not backtest_code:
            st.warning("请输入基金代码")
            return
        from datetime import timedelta

        end_date = datetime.now().date()
        start_date = end_date - timedelta(days=int(backtest_years * 365))
        frequency_map = {label: key for key, label in FREQUENCY_LABELS.items()}
        with st.spinner("正在读取历史净值并模拟定投路径..."):
            backtest = run_dca_backtest(
                backtest_code,
                backtest_amount,
                start_date.strftime("%Y-%m-%d"),
                end_date.strftime("%Y-%m-%d"),
                frequency=frequency_map.get(frequency_label, "monthly"),
            )
        if not backtest.get("ok"):
            st.warning(backtest.get("error", "无法完成模拟"))
            return

        r1, r2, r3, r4, r5 = st.columns(5)
        with r1:
            st.metric("累计投入", f"{backtest['total_invested']:,.0f} 元")
        with r2:
            st.metric("期末市值", f"{backtest['final_value']:,.0f} 元")
        with r3:
            st.metric("总收益", f"{backtest['total_profit']:,.0f} 元")
        with r4:
            st.metric("收益率", f"{backtest['total_return_pct']:.2f}%")
        with r5:
            st.metric("最大回撤", f"{backtest['max_drawdown_pct']:.2f}%")

        st.caption(
            "模拟区间："
            + backtest["start_date"]
            + " 至 "
            + backtest["end_date"]
            + "；投入次数："
            + str(backtest["investment_count"])
            + "；一次性买入收益率："
            + f"{backtest['lump_sum_return_pct']:.2f}%"
        )

        series_df = pd.DataFrame(backtest.get("series", []))
        if not series_df.empty:
            fig_bt = go.Figure()
            fig_bt.add_trace(go.Scatter(x=series_df["date"], y=series_df["invested"], name="累计投入", line=dict(color="#64748b")))
            fig_bt.add_trace(go.Scatter(x=series_df["date"], y=series_df["value"], name="定投资产", line=dict(color="#2563eb")))
            fig_bt.update_layout(
                paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
                xaxis=dict(gridcolor='#e2e8f0', color='#334155', title='日期'),
                yaxis=dict(gridcolor='#e2e8f0', color='#334155', title='金额(元)'),
                height=400, margin=dict(l=40, r=40, t=20, b=40),
                font=dict(color='#334155')
            )
            st.plotly_chart(fig_bt, use_container_width=True)

        st.info(backtest.get("data_scope", ""))

    st.markdown("### 止盈策略对比回测")
    st.caption("在历史定投基础上叠加“浮盈达到止盈线就减仓一批”的规则，对比纯定投，看你的止盈纪律在过去路径上是否更优。")
    from yaoniu_fund.domain.strategy_backtest import run_take_profit_backtest

    s1, s2, s3, s4 = st.columns([1, 1, 1, 1])
    with s1:
        tp_code = st.text_input("回测基金代码", value=fund_code if fund_code else "", key="tp_backtest_code")
    with s2:
        tp_amount = st.number_input("每次投入(元)", min_value=10.0, value=float(monthly_amount), step=100.0, key="tp_backtest_amount")
    with s3:
        tp_line = st.number_input("止盈线 (%)", min_value=5.0, value=30.0, step=5.0, key="tp_backtest_line")
    with s4:
        tp_years = st.number_input("回看年限", min_value=1, max_value=10, value=min(int(years), 5), key="tp_backtest_years")
    if st.button("开始止盈策略回测", key="run_tp_backtest"):
        if not tp_code:
            st.warning("请输入基金代码")
        else:
            from datetime import timedelta
            end_d = datetime.now().date()
            start_d = end_d - timedelta(days=int(tp_years * 365))
            with st.spinner("正在读取历史净值并模拟止盈策略..."):
                bt = run_take_profit_backtest(
                    tp_code, tp_amount, start_d.strftime("%Y-%m-%d"), end_d.strftime("%Y-%m-%d"),
                    take_profit_pct=tp_line,
                )
            if not bt.get("ok"):
                st.warning(bt.get("error", "无法完成回测"))
            else:
                tcol1, tcol2, tcol3 = st.columns(3)
                with tcol1:
                    st.metric("定投+止盈 收益率", f"{bt['rule']['profit_pct']:+.2f}%")
                with tcol2:
                    st.metric("纯定投 收益率", f"{bt['baseline_dca']['profit_pct']:+.2f}%")
                with tcol3:
                    st.metric("止盈策略优势", f"{bt['advantage_pp']:+.2f}pp")
                st.caption("累计投入 " + f"{bt['invested']:,.0f}" + " 元；止盈已落袋 " + f"{bt['rule']['realized']:,.0f}"
                           + " 元，剩余持仓 " + f"{bt['rule']['remaining_value']:,.0f}" + " 元；共减仓 " + str(len(bt['rule']['trims'])) + " 次。")
                if bt["rule"]["trims"]:
                    st.dataframe(pd.DataFrame([
                        {"日期": t["date"], "净值": t["nav"], "当时浮盈": f"{t['profit_pct']:.1f}%", "落袋": f"{t['cash']:,.0f} 元"}
                        for t in bt["rule"]["trims"]
                    ]), width="stretch", hide_index=True)
                st.info(bt.get("data_scope", ""))


def show_valuation_alert():
    """热度与价格分位 — fact readouts only, not trade advice."""
    from yaoniu_fund.application.valuation_tracker import ValuationTracker
    tracker = ValuationTracker()
    
    st.markdown("### 热度与价格分位（本地读数）")
    st.info(
        "本页只记录情绪分与价格分位等客观读数；区间标签不是买卖指令。"
        "是否配置或控仓请到“今天”页看远程 AI。"
    )
    
    # 获取当前估值
    sentiment = enhanced_analyzer.tech_analyzer.get_market_sentiment()
    valuation = enhanced_analyzer.tech_analyzer.get_valuation_percentile()
    
    # 记录当前估值
    tracker.record_market_valuation(
        sentiment['score'], 
        sentiment['level'],
        valuation['pe_percentile'],
        valuation['level']
    )
    
    st.markdown("---")
    st.markdown("### 当前市场读数")
    
    c1, c2, c3 = st.columns(3)
    with c1:
        score = sentiment['score']
        color = '#dc2626' if score > 70 else ('#16a34a' if score < 30 else '#ca8a04')
        st.markdown(
            '<div style="background:#ffffff;border-radius:8px;padding:20px;text-align:center;border:1px solid #d9e2ec;">'
            '<div style="color:#64748b;font-size:13px;">市场情绪</div>'
            '<div style="font-size:28px;font-weight:700;color:' + color + ';">' + str(score) + '/100</div>'
            '<div style="color:#64748b;font-size:12px;">' + sentiment['level'] + '</div>'
            '</div>',
            unsafe_allow_html=True
        )
    with c2:
        pe = valuation['pe_percentile']
        color = '#dc2626' if pe > 70 else ('#16a34a' if pe < 30 else '#ca8a04')
        st.markdown(
            '<div style="background:#ffffff;border-radius:8px;padding:20px;text-align:center;border:1px solid #d9e2ec;">'
            '<div style="color:#64748b;font-size:13px;">价格分位</div>'
            '<div style="font-size:28px;font-weight:700;color:' + color + ';">' + str(pe) + '%</div>'
            '<div style="color:#64748b;font-size:12px;">' + valuation['level'] + '</div>'
            '</div>',
            unsafe_allow_html=True
        )
    with c3:
        # Facts only — no local buy/sell verdict. Remote AI is the decision brain.
        if score < 30 and pe < 30:
            zone = '情绪与价格分位同处偏低区'
            zone_color = '#16a34a'
        elif score < 50 and pe < 50:
            zone = '情绪与价格分位偏中低'
            zone_color = '#ca8a04'
        elif score > 70 and pe > 70:
            zone = '情绪与价格分位同处偏高区'
            zone_color = '#dc2626'
        else:
            zone = '情绪与价格分位未同向极端'
            zone_color = '#64748b'

        st.markdown(
            '<div style="background:#ffffff;border-radius:8px;padding:20px;text-align:center;border:1px solid #d9e2ec;">'
            '<div style="color:#64748b;font-size:13px;">区间事实（非买卖结论）</div>'
            '<div style="font-size:16px;font-weight:700;color:' + zone_color + ';">' + zone + '</div>'
            '<div style="color:#64748b;font-size:11px;margin-top:8px;">买卖请到“今天”页问远程 AI</div>'
            '</div>',
            unsafe_allow_html=True
        )
    
    # 显示趋势
    st.markdown("---")
    st.markdown("### 市场趋势")
    trend = tracker.get_market_trend()
    st.write("**趋势:** " + trend['trend'] + " | **变化:** " + str(trend['change']) + "分")
    
    # 显示历史（每天只显示一条）
    history = tracker.get_market_history(7)
    if history:
        st.markdown("**近7天价格分位记录:**")
        seen_dates = set()
        for r in reversed(history):
            date = r['date'][:10]
            if date not in seen_dates:
                seen_dates.add(date)
                st.write("  " + date + ": 情绪" + str(r['score']) + "分, 价格分位" + str(r['pe_percentile']) + "%")
                if len(seen_dates) >= 5:
                    break
    
    st.markdown("---")
    st.markdown("### 价格分位区间说明")
    
    interval_html = (
        '<table style="width:100%;border-collapse:collapse;background:#ffffff;border-radius:8px;overflow:hidden;">'
        '<thead><tr style="background:#f8fafc;">'
        '<th style="padding:12px;text-align:left;color:#64748b;">价格分位区间</th>'
        '<th style="padding:12px;text-align:left;color:#64748b;">状态标签</th>'
        '<th style="padding:12px;text-align:left;color:#64748b;">说明</th>'
        '</tr></thead><tbody>'
        '<tr><td style="padding:12px;border-bottom:1px solid #e2e8f0;color:#16a34a;">0-20% 低位</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">低位区间</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">历史分位偏低（事实）；买卖由远程 AI 判断</td></tr>'
        '<tr><td style="padding:12px;border-bottom:1px solid #e2e8f0;color:#22c55e;">20-40% 偏低</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">偏低区间</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">历史分位中低（事实）；买卖由远程 AI 判断</td></tr>'
        '<tr><td style="padding:12px;border-bottom:1px solid #e2e8f0;color:#ca8a04;">40-60% 合理</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">居中区间</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">历史分位居中（事实）；买卖由远程 AI 判断</td></tr>'
        '<tr><td style="padding:12px;border-bottom:1px solid #e2e8f0;color:#ea580c;">60-80% 偏高</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">偏高区间</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">历史分位中高（事实）；买卖由远程 AI 判断</td></tr>'
        '<tr><td style="padding:12px;border-bottom:1px solid #e2e8f0;color:#dc2626;">80-100% 高位</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">高位区间</td><td style="padding:12px;border-bottom:1px solid #e2e8f0;">历史分位偏高（事实）；买卖由远程 AI 判断</td></tr>'
        '</tbody></table>'
    )
    st.markdown(interval_html, unsafe_allow_html=True)
    st.info("观察基金统一在“研究 → 观察列表”维护，市场温度页不再提供第二套监控入口。")
    if st.button("打开观察列表", type="secondary", key="open_personal_watchlist"):
        request_navigation(
            "基金研究",
            workspace_target_key=RESEARCH_TARGET_TAB_KEY,
            subpage="观察列表",
        )


def show_custom_alert_rules():
    """用户自定义提醒规则。"""
    from yaoniu_fund.application.alert_rules import AlertRuleManager, METRIC_OPTIONS

    manager = AlertRuleManager()
    metric_labels = {label: key for key, label in METRIC_OPTIONS.items()}

    st.markdown("### 自定义提醒规则")
    st.info("规则会在每日自动更新或点击“更新数据”时检查，触发后写入提醒收件箱。")

    with st.form("custom_alert_rule_form"):
        c1, c2, c3, c4 = st.columns([1.2, 1.2, .8, .8])
        with c1:
            rule_name = st.text_input("规则名称", placeholder="例如：价格分位低于30提醒")
        with c2:
            metric_label = st.selectbox("指标", list(metric_labels.keys()))
        with c3:
            operator = st.selectbox("条件", ["<=", ">="])
        with c4:
            threshold = st.number_input("阈值", value=30.0, step=1.0)
        enabled = st.checkbox("启用规则", value=True)
        submitted = st.form_submit_button("添加规则", type="primary")
        if submitted:
            manager.add_rule(rule_name, metric_labels[metric_label], operator, threshold, enabled)
            queue_flash("success", "已添加提醒规则")
            st.rerun()

    rules = manager.list_rules()
    if not rules:
        st.info("暂无自定义提醒规则")
        return

    rows = []
    for rule in rules:
        rows.append({
            "名称": rule.get("name", ""),
            "指标": METRIC_OPTIONS.get(rule.get("metric"), rule.get("metric")),
            "条件": rule.get("operator", "<="),
            "阈值": rule.get("threshold", 0),
            "状态": "启用" if rule.get("enabled", True) else "暂停",
            "创建时间": rule.get("created_at", ""),
        })
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    st.markdown("**管理规则**")
    for rule in rules:
        col1, col2, col3 = st.columns([3, 1, 1])
        with col1:
            st.write(rule.get("name", "自定义提醒"))
        with col2:
            next_enabled = not bool(rule.get("enabled", True))
            if st.button("暂停" if rule.get("enabled", True) else "启用", key="toggle_rule_" + rule.get("id", "")):
                manager.set_enabled(rule.get("id"), next_enabled)
                st.rerun()
        with col3:
            if st.button("删除", key="delete_rule_" + rule.get("id", "")):
                manager.delete_rule(rule.get("id"))
                st.rerun()


def render_report_export(key_prefix="report_export"):
    """Build and offer the review report (Excel / HTML) for download.

    Self-contained: rebuilds plans, workbench and the action workflow so it can
    be shown on the console without depending on the AI-plan page.
    """
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager, build_review_workbench
    from yaoniu_fund.application.report_exporter import (
        build_review_report_context,
        build_review_report_html,
        build_review_report_xlsx,
        report_filename,
    )

    plans = DecisionPlanManager().list_plans()
    portfolio_value = portfolio_manager.calculate_portfolio_value()
    workbench = build_review_workbench(plans, portfolio_value)
    action_workflow, _ = build_current_review_workflow()
    report_context = build_review_report_context(
        portfolio_value, plans, workbench, action_workflow=action_workflow
    )
    report_xlsx = build_review_report_xlsx(report_context)
    report_html = build_review_report_html(report_context).encode("utf-8")

    export_col1, export_col2, export_col3 = st.columns([1, 1, 2])
    with export_col1:
        st.download_button(
            "导出 Excel 复盘报告",
            data=report_xlsx,
            file_name=report_filename(ext="xlsx"),
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=key_prefix + "_xlsx",
        )
    with export_col2:
        st.download_button(
            "导出 HTML 复盘报告",
            data=report_html,
            file_name=report_filename(ext="html"),
            mime="text/html",
            key=key_prefix + "_html",
        )
    with export_col3:
        st.caption("报告包含组合概览、当前持仓、AI 复盘队列、全部计划和数据边界，适合周报/月报复盘。")


def show_decision_plan_tracker():
    """AI decision plan tracking and review alerts."""
    from yaoniu_fund.application.decision_plan_manager import (
        DecisionPlanManager,
        PLAN_TYPE_LABELS,
        TRIGGER_LABELS,
        build_review_workbench,
        describe_trigger,
    )
    from yaoniu_fund.application.scheduler import NotificationManager

    manager = DecisionPlanManager()
    plan_type_labels = {label: key for key, label in PLAN_TYPE_LABELS.items()}
    trigger_labels = {label: key for key, label in TRIGGER_LABELS.items()}

    st.markdown("### AI 复盘工作台")
    st.info("把 AI 建议沉淀成跟踪计划后，这里优先显示今天最该复盘的事项；提醒只用于复盘，不自动交易。")

    plans = manager.list_plans()
    portfolio_value = portfolio_manager.calculate_portfolio_value()
    workbench = build_review_workbench(plans, portfolio_value)
    summary = workbench.get("summary", {})

    m1, m2, m3, m4, m5 = st.columns(5)
    with m1:
        st.metric("已触发", summary.get("triggered", 0))
    with m2:
        st.metric("跟踪中", summary.get("watching", 0))
    with m3:
        st.metric("活跃计划", summary.get("active", 0))
    with m4:
        st.metric("已延后", summary.get("snoozed", 0))
    with m5:
        st.metric("未匹配持仓", summary.get("missing_holding", 0))

    review_items = workbench.get("items", [])
    actionable_items = [item for item in review_items if item.get("priority") in ["high", "medium"]]
    if actionable_items:
        review_rows = []
        for item in actionable_items:
            review_rows.append({
                "基金": item.get("fund_name", "") + " (" + item.get("fund_code", "") + ")",
                "计划": item.get("plan_type_label", ""),
                "状态": item.get("state", ""),
                "当前值": str(item.get("current_value", 0)) + "%",
                "复盘线": item.get("next_trigger", ""),
                "处理状态": item.get("handling_state", ""),
                "上次触发": item.get("last_triggered_at", ""),
            })
        st.markdown("**今日复盘队列**")
        st.dataframe(pd.DataFrame(review_rows), width="stretch", hide_index=True)
    elif plans:
        st.success("当前没有触发复盘条件的 AI 计划，继续按原计划观察。")

    col_check, col_count = st.columns([1, 3])
    with col_check:
        if st.button("立即检查计划", type="primary", key="check_decision_plans"):
            alerts = manager.evaluate(portfolio_value)
            nm = NotificationManager()
            for alert in alerts:
                nm.add_alert(
                    alert["fund_code"],
                    alert["fund_name"],
                    alert["alert_type"],
                    alert["message"],
                    priority=alert.get("priority", "normal"),
                    details=alert.get("details"),
                )
            if alerts:
                st.success("已触发 " + str(len(alerts)) + " 条 AI计划复盘提醒")
            else:
                st.info("暂无计划触发复盘条件")
    with col_count:
        active_count = len(manager.list_plans(include_inactive=False))
        st.caption("当前活跃计划：" + str(active_count) + " 个")

    with st.expander("手动新增复盘计划", expanded=False):
        with st.form("manual_decision_plan_form"):
            c1, c2, c3 = st.columns([1, 1.4, 1])
            with c1:
                fund_code = st.text_input("基金代码", placeholder="例如：018229")
            with c2:
                fund_name = st.text_input("基金名称", placeholder="可选")
            with c3:
                plan_type_label = st.selectbox("计划类型", list(plan_type_labels.keys()))
            c4, c5, c6 = st.columns([1.4, 1, 2])
            with c4:
                trigger_label = st.selectbox("复盘条件", list(trigger_labels.keys()))
            with c5:
                trigger_value = st.number_input("复盘线(%)", value=20.0, step=1.0)
            with c6:
                summary = st.text_input("计划摘要", placeholder="例如：盈利到20%时复盘是否分批止盈")
            submitted = st.form_submit_button("新增计划", type="primary")
            if submitted:
                plan = manager.add_manual_plan(
                    fund_code,
                    fund_name or (fund_analyzer.get_fund_name(fund_code) if fund_code else ""),
                    plan_type_labels[plan_type_label],
                    summary or plan_type_label,
                    trigger_labels[trigger_label],
                    trigger_value,
                    action_plan=[summary] if summary else [],
                )
                if plan:
                    queue_flash("success", "已新增 AI 决策计划")
                    st.rerun()
                else:
                    st.warning("请输入有效基金代码")

    if not plans:
        st.info("暂无 AI 决策计划。可以先在“我的组合”或“基金研究”里生成 AI 建议后保存。")
        return

    rows = []
    review_by_id = {item.get("plan_id"): item for item in review_items}
    for plan in plans:
        triggers = "；".join(describe_trigger(t) for t in plan.get("triggers", []) if t.get("enabled", True))
        review = review_by_id.get(plan.get("id"), {})
        rows.append({
            "基金": plan.get("fund_name", "") + " (" + plan.get("fund_code", "") + ")",
            "类型": PLAN_TYPE_LABELS.get(plan.get("plan_type"), plan.get("plan_type")),
            "结论": plan.get("decision_label", ""),
            "复盘状态": review.get("state", ""),
            "处理状态": review.get("handling_state", ""),
            "复盘条件": triggers,
            "状态": {"active": "跟踪中", "paused": "已暂停", "completed": "已完成"}.get(plan.get("status"), plan.get("status")),
            "创建时间": plan.get("created_at", ""),
            "上次触发": plan.get("last_triggered_at", ""),
        })
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    st.markdown("**管理计划**")
    for plan in plans:
        plan_id = plan.get("id", "")
        title = plan.get("fund_name", "基金") + " (" + plan.get("fund_code", "") + ")"
        with st.expander(title + "｜" + PLAN_TYPE_LABELS.get(plan.get("plan_type"), "AI计划"), expanded=False):
            st.write(plan.get("summary", ""))
            for step in plan.get("action_plan", [])[:5]:
                st.write("- " + str(step))
            trigger_text = "；".join(describe_trigger(t) for t in plan.get("triggers", []) if t.get("enabled", True))
            if trigger_text:
                st.caption("复盘条件：" + trigger_text)
            st.caption("风格：" + str(plan.get("advice_style", "")) + " | 创建：" + str(plan.get("created_at", "")))
            review = review_by_id.get(plan_id, {})
            st.caption(
                "处理状态："
                + str(review.get("handling_state", "未处理"))
                + " | 上次处理："
                + str(plan.get("last_handled_at", "") or "-")
            )
            latest_note = str(plan.get("last_handled_note", "") or "")
            if latest_note:
                st.caption("最近备注：" + latest_note)
            note = st.text_input("本次处理备注", value="", key="plan_note_" + plan_id, placeholder="例如：已复盘，先观察一周")
            h1, h2, h3 = st.columns([1, 1, 2])
            with h1:
                if st.button("标记已处理", key="process_plan_" + plan_id):
                    manager.mark_processed(plan_id, note=note, portfolio_value=portfolio_value)
                    st.rerun()
            with h2:
                if st.button("延后7天", key="snooze_plan_" + plan_id):
                    manager.snooze_plan(plan_id, days=7, note=note, portfolio_value=portfolio_value)
                    st.rerun()
            with h3:
                triggers = plan.get("triggers", []) or []
                if triggers:
                    trigger_options = [
                        str(index + 1) + ". " + describe_trigger(trigger)
                        for index, trigger in enumerate(triggers)
                    ]
                    selected_trigger = st.selectbox("调整复盘线", trigger_options, key="trigger_select_" + plan_id)
                    selected_index = trigger_options.index(selected_trigger)
                    current_trigger_value = float(triggers[selected_index].get("value", 0))
                    new_trigger_value = st.number_input(
                        "新的复盘线(%)",
                        value=current_trigger_value,
                        step=1.0,
                        key="trigger_value_" + plan_id,
                    )
                    if st.button("保存复盘线", key="save_trigger_" + plan_id):
                        manager.update_trigger_value(
                            plan_id,
                            selected_index,
                            new_trigger_value,
                            note=note,
                            portfolio_value=portfolio_value,
                        )
                        st.rerun()
            c1, c2, c3 = st.columns([1, 1, 1])
            with c1:
                if plan.get("status") == "active":
                    if st.button("暂停", key="pause_plan_" + plan_id):
                        manager.set_status(plan_id, "paused")
                        st.rerun()
                else:
                    if st.button("恢复", key="resume_plan_" + plan_id):
                        manager.set_status(plan_id, "active")
                        st.rerun()
            with c2:
                if st.button("标记完成", key="complete_plan_" + plan_id):
                    manager.set_status(plan_id, "completed")
                    st.rerun()
            with c3:
                if st.button("删除", key="delete_plan_" + plan_id):
                    manager.delete_plan(plan_id)
                    st.rerun()


def show_email_settings():
    """邮件设置"""
    from yaoniu_fund.infrastructure.providers.email_notifier import EmailNotifier
    from yaoniu_fund.application.scheduler import get_scheduler
    
    st.markdown("### 邮件设置")
    st.info("配置QQ邮箱，系统将每天自动发送持仓报告和价格分位提醒")
    
    # 显示调度状态
    sched = get_scheduler()
    status = sched.get_status()
    st.markdown("**自动任务状态:**")
    st.write("  运行状态: " + ("运行中" if status['running'] else "未启动"))
    st.write("  上次更新: " + status['last_update'])
    st.write("  更新时间: " + status['next_update'])
    
    st.markdown("---")
    
    notifier = EmailNotifier()
    config = notifier.config
    
    with st.form("email_config"):
        st.markdown("**QQ邮箱配置**")
        
        sender = st.text_input(
            "发件人邮箱",
            value=config.get('sender', ''),
            placeholder="your@qq.com"
        )
        
        password = st.text_input(
            "授权码",
            value="",
            type="password",
            placeholder=(
                "留空则保留已有授权码（当前：已配置）"
                if config.get('password') else
                "在QQ邮箱设置中获取"
            )
        )
        
        receiver = st.text_input(
            "收件人邮箱",
            value=config.get('receiver', ''),
            placeholder="留空则发给自己"
        )
        
        st.markdown("""
        **获取授权码方法:**
        1. 登录QQ邮箱 → 设置 → 账户
        2. 找到"POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV服务"
        3. 开启"POP3/SMTP服务"
        4. 按提示发送短信验证
        5. 获取授权码（16位字母）
        """)
        
        submitted = st.form_submit_button("保存配置", type="primary")
        
        if submitted:
            next_password = password.strip() or str(config.get('password') or '')
            if sender and next_password:
                notifier.save_config(sender, next_password, receiver)
                st.success("配置已保存！")
            else:
                st.error("请填写邮箱和授权码")
    
    st.markdown("---")
    
    # 测试连接
    if notifier.config.get('sender') and notifier.config.get('password'):
        st.markdown("**测试邮件发送**")
        if st.button("发送测试邮件"):
            with st.spinner("正在发送..."):
                success, msg = notifier.send_alert(
                    "要牛基金系统测试",
                    "这是一封测试邮件，说明邮件提醒功能正常工作。"
                )
                if success:
                    st.success(msg)
                else:
                    st.error(msg)
    
    # 发送每日报告
    st.markdown("---")
    st.markdown("**手动发送报告**")
    if st.button("发送今日报告"):
        with st.spinner("正在生成报告..."):
            from yaoniu_fund.infrastructure.providers.email_notifier import send_daily_report
            success, msg = send_daily_report(force=True)
            if success:
                st.success(msg)
            else:
                st.error(msg)


def show_ai_settings():
    """AI 设置"""
    from yaoniu_fund.infrastructure.providers.ai_provider import (
        AIConfigManager,
        clear_ai_response_cache,
        test_ai_connection,
    )

    manager = AIConfigManager()
    config = manager.load()

    st.markdown("### AI 设置")
    st.info(
        "投资结论必须由远程 AI 生成。本地只收集事实与做算术；"
        "未启用远程 AI 时暂停买入/加仓/卖出建议。"
        "任意 OpenAI 兼容服务可用「自定义」填 Base URL + Key + 模型名。"
    )

    provider_options = {
        "local": "未接入（暂停决策）",
        "custom": "自定义 (OpenAI 兼容)",
        "openai": "OpenAI",
        "deepseek": "DeepSeek",
        "mimo": "MiMo",
    }
    provider_keys = list(provider_options.keys())
    current_provider = config.get("provider", "local")
    provider_index = provider_keys.index(current_provider) if current_provider in provider_keys else 0
    provider_labels = list(provider_options.values())
    if st.session_state.get("ai_settings_provider") not in provider_labels:
        st.session_state["ai_settings_provider"] = provider_labels[provider_index]
    provider_label = st.selectbox(
        "AI 提供商",
        provider_labels,
        key="ai_settings_provider",
        help="这里只展示当前提供商的配置，切换后再保存才会生效。",
    )
    provider = provider_keys[provider_labels.index(provider_label)]

    with st.form("ai_config"):
        advice_style = st.selectbox(
            "建议风格",
            ADVICE_STYLE_OPTIONS,
            index=ADVICE_STYLE_OPTIONS.index(normalize_advice_style(config.get("advice_style"))),
            help="只调节远程 AI 的执行节奏和仓位强度，不生成第二套本地结论。",
        )
        st.caption(ADVICE_STYLE_DESCRIPTIONS[advice_style])
        remote_enabled = st.checkbox(
            "启用远程 AI 决策大脑",
            value=bool(config.get("remote_enabled", False)),
            disabled=provider == "local",
        )

        provider_payload = {}
        if provider == "custom":
            st.markdown("**自定义 OpenAI 兼容服务**")
            provider_payload["custom_base_url"] = st.text_input(
                "Base URL",
                value=config.get("custom_base_url", ""),
                placeholder="例如 https://api.example.com/v1",
            ).strip()
            provider_payload["custom_model"] = st.text_input(
                "模型名",
                value=config.get("custom_model", ""),
                placeholder="例如 qwen-plus",
            ).strip()
            provider_payload["custom_api_key"] = st.text_input(
                "API Key",
                value="",
                type="password",
                placeholder="留空保留已有 Key（当前：" + manager.mask_key(config.get("custom_api_key", "")) + "）",
            ).strip()
        elif provider == "openai":
            provider_payload["openai_model"] = st.text_input(
                "OpenAI 模型",
                value=config.get("openai_model", "gpt-5.5"),
            ).strip() or "gpt-5.5"
            provider_payload["openai_api_key"] = st.text_input(
                "OpenAI API Key",
                value="",
                type="password",
                placeholder="留空保留已有 Key（当前：" + manager.mask_key(config.get("openai_api_key", "")) + "）",
            ).strip()
        elif provider == "deepseek":
            provider_payload["deepseek_model"] = st.text_input(
                "DeepSeek 模型",
                value=config.get("deepseek_model", "deepseek-v4-flash"),
            ).strip() or "deepseek-v4-flash"
            provider_payload["deepseek_api_key"] = st.text_input(
                "DeepSeek API Key",
                value="",
                type="password",
                placeholder="留空保留已有 Key（当前：" + manager.mask_key(config.get("deepseek_api_key", "")) + "）",
            ).strip()
        elif provider == "mimo":
            provider_payload["mimo_model"] = st.text_input(
                "MiMo 模型",
                value=config.get("mimo_model", "mimo-v2.5-pro"),
            ).strip() or "mimo-v2.5-pro"
            provider_payload["mimo_api_key"] = st.text_input(
                "MiMo API Key",
                value="",
                type="password",
                placeholder="留空保留已有 Key（当前：" + manager.mask_key(config.get("mimo_api_key", "")) + "）",
            ).strip()
        else:
            st.caption("未接入时仍可查看账本和市场事实，但不会生成任何投资结论。")

        saved = st.form_submit_button("保存 AI 设置", type="primary")
        if saved:
            previous_style = normalize_advice_style(config.get("advice_style"))
            next_config = manager.save(
                {
                    "provider": provider,
                    "remote_enabled": bool(remote_enabled and provider != "local"),
                    "advice_style": advice_style,
                    **provider_payload,
                },
                preserve_blank_keys=True,
            )
            config = next_config
            st.session_state["global_advice_style"] = advice_style
            if advice_style != previous_style:
                clear_ai_response_cache("daily:")
            if next_config["provider"] == "local" or not next_config["remote_enabled"]:
                st.success("已保存：远程 AI 未启用，系统将暂停生成任何买卖建议。")
            else:
                st.success("已保存：" + provider_options[next_config["provider"]] + " 将作为唯一投资决策大脑；本地只供事实。")

    active = provider_options.get(config.get("provider", "local"), "未接入")
    st.markdown("---")
    st.markdown("### 当前状态")
    st.write("提供商：" + active)
    st.write("远程 AI：" + ("已启用" if config.get("remote_enabled") and config.get("provider") != "local" else "未启用（暂停决策）"))
    st.write("建议风格：" + normalize_advice_style(config.get("advice_style")))
    key_field = {
        "custom": "custom_api_key",
        "openai": "openai_api_key",
        "deepseek": "deepseek_api_key",
        "mimo": "mimo_api_key",
    }.get(config.get("provider"))
    if key_field:
        st.write("当前 Key：" + manager.mask_key(config.get(key_field, "")))

    if st.session_state.get("ai_connection_test_result"):
        last_result = st.session_state["ai_connection_test_result"]
        if last_result.get("ok"):
            st.success(last_result.get("provider", "AI") + "：" + last_result.get("message", "连接正常"))
        else:
            st.error(last_result.get("provider", "AI") + " 连接失败：" + last_result.get("message", "未知错误"))

    if st.button("测试 AI 连接", type="secondary"):
        with st.spinner("正在测试 AI 连接..."):
            test_result = test_ai_connection(manager.load())
        st.session_state["ai_connection_test_result"] = test_result
        st.rerun()


def show_ui_settings():
    """Personal display preferences kept out of the daily sidebar."""
    from yaoniu_fund.ui.preferences import apply_preset, modules_by_group, save_ui_prefs

    st.markdown("### 界面设置")
    st.caption("五个主入口始终保留；这里只控制低频内容是否显示。")
    p1, p2 = st.columns(2)
    with p1:
        if st.button("日常精简", key="ui_preset_daily", use_container_width=True):
            apply_preset("daily")
            _load_ui_prefs_into_session(force=True)
            queue_flash("success", "已切换为日常精简界面。")
            st.rerun()
    with p2:
        if st.button("全部显示", key="ui_preset_all", use_container_width=True):
            apply_preset("all")
            _load_ui_prefs_into_session(force=True)
            queue_flash("success", "已显示全部低频模块。")
            st.rerun()

    prefs = _load_ui_prefs_into_session()
    modules = dict(prefs.get("modules") or {})
    with st.form("ui_module_settings"):
        for group, items in modules_by_group().items():
            st.markdown("**" + group + "**")
            for item in items:
                module_id = item["id"]
                modules[module_id] = st.checkbox(
                    item["label"],
                    value=bool(modules.get(module_id, item["default"])),
                    key="ui_setting_" + module_id,
                )
        if st.form_submit_button("保存界面设置", type="primary"):
            save_ui_prefs(modules)
            _load_ui_prefs_into_session(force=True)
            queue_flash("success", "界面设置已保存。")
            st.rerun()


def show_backup_restore_settings():
    """Backup and restore local configuration / personal data."""
    from yaoniu_fund.infrastructure.storage.backup import (
        MODE_CONFIG,
        MODE_FULL,
        backup_filename,
        backup_summary,
        create_backup_bytes,
        inspect_backup,
        restore_backup,
    )
    from yaoniu_fund.infrastructure.providers.ai_provider import AIConfigManager
    from yaoniu_fund.infrastructure.storage.paths import DATA_DIR
    from yaoniu_fund.infrastructure.providers.email_notifier import EmailNotifier

    st.markdown("### 备份与恢复")
    st.caption(
        "适合换电脑、升级前留档或重装后恢复。所有导出与恢复前快照均强制脱敏，"
        "不会写入 AI API Key 或邮箱授权码。"
    )

    config_bytes = create_backup_bytes(MODE_CONFIG, include_sensitive=False)
    full_bytes = create_backup_bytes(MODE_FULL, include_sensitive=False)
    config_summary = backup_summary(inspect_backup(config_bytes))
    full_summary = backup_summary(inspect_backup(full_bytes))
    ai_config = AIConfigManager().load()
    configured_ai_keys = sum(1 for key in ["custom_api_key", "openai_api_key", "deepseek_api_key", "mimo_api_key"] if ai_config.get(key))
    email_config = EmailNotifier().config
    email_ready = bool(email_config.get("sender") and email_config.get("password"))
    backup_dir = DATA_DIR / "local_backups"
    latest_backup = None
    if backup_dir.exists():
        backups = sorted(backup_dir.glob("*.zip"), key=lambda path: path.stat().st_mtime, reverse=True)
        latest_backup = backups[0] if backups else None

    b1, b2, b3, b4 = st.columns(4)
    b1.metric("导出密钥", "强制脱敏")
    b2.metric("配置备份文件", config_summary["file_count"])
    b3.metric("完整备份文件", full_summary["file_count"])
    b4.metric("本机密钥", str(configured_ai_keys + (1 if email_ready else 0)) + " 项")
    if latest_backup:
        st.caption("最近恢复前自动备份：" + latest_backup.name)
    else:
        st.caption("暂无恢复前自动备份；首次恢复前系统会自动生成。")

    c1, c2 = st.columns(2)
    with c1:
        st.download_button(
            "导出配置",
            data=config_bytes,
            file_name=backup_filename(MODE_CONFIG),
            mime="application/zip",
            help="仅包含 AI/邮件配置、提醒规则、风险预算、止盈止损纪律等规则配置。",
            key="download_config_backup",
        )
    with c2:
        st.download_button(
            "导出完整备份",
            data=full_bytes,
            file_name=backup_filename(MODE_FULL),
            mime="application/zip",
            help="额外包含持仓、观察列表、复盘历史、决策记录、通知和缓存等本地个人数据。",
            key="download_full_backup",
        )

    st.markdown("---")
    uploaded = st.file_uploader("导入备份文件", type=["zip"], key="restore_backup_file")
    if not uploaded:
        st.info("请选择由本系统导出的 `.zip` 备份文件。")
        return

    backup_bytes = uploaded.getvalue()
    try:
        manifest = inspect_backup(backup_bytes)
        summary = backup_summary(manifest)
    except Exception as exc:
        st.error("无法读取备份：" + str(exc))
        return

    label = "完整备份" if summary["mode"] == MODE_FULL else "配置备份"
    st.success(
        "已识别：" + label
        + "；文件数 " + str(summary["file_count"])
        + "；创建时间 " + str(summary["created_at"] or "未知")
    )
    if summary["removed_sensitive_count"]:
        st.caption("该备份已移除 " + str(summary["removed_sensitive_count"]) + " 个敏感字段。")

    restore_scope_label = st.radio(
        "恢复范围",
        ["只恢复配置", "恢复完整备份"],
        index=1 if summary["mode"] == MODE_FULL else 0,
        horizontal=True,
        key="restore_scope",
    )
    restore_mode = MODE_FULL if restore_scope_label.startswith("恢复完整") else MODE_CONFIG
    restore_sensitive = st.checkbox(
        "恢复备份里的 AI API Key 和邮箱授权码",
        value=False,
        key="restore_sensitive",
        help="默认关闭：导入配置时保留本机已有密钥，不用担心被空值覆盖。",
    )
    confirmed = st.checkbox(
        "我确认恢复会覆盖本地同名数据，恢复前自动备份当前数据",
        value=False,
        key="restore_confirmed",
    )
    if st.button("开始恢复", type="primary", disabled=not confirmed, key="restore_backup_run"):
        try:
            result = restore_backup(
                backup_bytes,
                restore_mode=restore_mode,
                include_sensitive=restore_sensitive,
                backup_current=True,
            )
            portfolio_manager.reload_from_disk()
            st.cache_data.clear()
            st.success("恢复完成：" + str(len(result["restored"])) + " 个文件已恢复。")
            if result.get("pre_restore_path"):
                st.caption("恢复前备份已保存到：" + result["pre_restore_path"])
            if result.get("skipped"):
                st.caption("已跳过：" + "、".join(result["skipped"]))
        except Exception as exc:
            st.error("恢复失败：" + str(exc))


def render_risk_budget_discipline(holdings, total_value, key_prefix="risk_budget"):
    from yaoniu_fund.domain.portfolio_rebalancer import classify_fund
    from yaoniu_fund.domain.portfolio_risk_manager import PortfolioRiskManager
    from yaoniu_fund.domain.risk_budget import build_budget_check
    from yaoniu_fund.application.discipline_configuration_service import (
        load_risk_budget_configuration,
        save_risk_budget_configuration,
    )
    from yaoniu_fund.ui.components.configuration import render_configuration_save_result

    st.markdown("#### 仓位纪律（自定义上限）")
    loaded = load_risk_budget_configuration()
    if not loaded["ok"]:
        st.error(loaded["message"])
        return
    manager = loaded["manager"]
    configuration = loaded["configuration"]
    present_cats = sorted({classify_fund(h.get("name", "")) for h in holdings})
    present_themes = sorted({PortfolioRiskManager._classify(h.get("name", "")) for h in holdings})
    cat_caps = configuration["category_caps"]
    theme_caps = configuration["theme_caps"]

    with st.expander("设置风险预算上限", expanded=False):
        st.caption("上限为占组合的百分比，留空或 0 表示不限制。")
        new_single = st.number_input(
            "单只基金上限 (%)", min_value=0.0, max_value=100.0,
            value=configuration["single_fund_cap"], step=1.0, key=key_prefix + "_single",
        )
        new_cat = {}
        if present_cats:
            st.caption("资产大类上限 (%)")
            ccols = st.columns(min(3, len(present_cats)))
            for i, cat in enumerate(present_cats):
                with ccols[i % len(ccols)]:
                    new_cat[cat] = st.number_input(
                        cat, min_value=0.0, max_value=100.0,
                        value=float(cat_caps.get(cat, 0)), step=1.0, key=key_prefix + "_cat_" + cat,
                    )
        new_theme = {}
        if present_themes:
            st.caption("行业主题上限 (%)")
            tcols = st.columns(min(3, len(present_themes)))
            for i, theme in enumerate(present_themes):
                with tcols[i % len(tcols)]:
                    new_theme[theme] = st.number_input(
                        theme, min_value=0.0, max_value=100.0,
                        value=float(theme_caps.get(theme, 0)), step=1.0, key=key_prefix + "_theme_" + theme,
                    )
        if st.button("保存风险预算", key=key_prefix + "_save"):
            saved = save_risk_budget_configuration(
                single_fund_cap=new_single,
                category_caps=new_cat,
                theme_caps=new_theme,
            )
            render_configuration_save_result(saved, success_message="风险预算已保存。")

    breaches = build_budget_check(holdings, total_value, manager)
    if breaches:
        st.warning(str(len(breaches)) + " 项超出风险预算上限（同样会出现在“今天”页）")
        breach_rows = [{
            "维度": b["dimension_label"],
            "对象": b["name"],
            "当前占比": f"{b['current_pct']:.1f}%",
            "上限": f"{b['limit_pct']:.1f}%",
            "超出": f"+{b['over_pct']:.1f}%",
        } for b in breaches]
        st.dataframe(pd.DataFrame(breach_rows), width="stretch", hide_index=True)
    else:
        st.success("当前持仓未超出已设的风险预算上限。")


def render_sell_discipline(holdings, key_prefix="sell_discipline"):
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager
    from yaoniu_fund.domain.sell_discipline import build_sell_discipline, staged_exit_plan
    from yaoniu_fund.application.discipline_configuration_service import (
        load_sell_discipline_configuration,
        save_sell_discipline_configuration,
    )
    from yaoniu_fund.ui.components.configuration import render_configuration_save_result

    st.markdown("#### 卖出与止盈纪律")
    loaded = load_sell_discipline_configuration()
    if not loaded["ok"]:
        st.error(loaded["message"])
        return
    config = loaded["config"]
    configuration = loaded["configuration"]
    with st.expander("设置纪律线", expanded=False):
        c1, c2, c3 = st.columns(3)
        with c1:
            tp = st.number_input("止盈线 (%)", value=configuration["take_profit_pct"], step=5.0, key=key_prefix + "_tp")
        with c2:
            sl = st.number_input("止损线 (%)", value=configuration["stop_loss_pct"], step=5.0, key=key_prefix + "_sl")
        with c3:
            dd = st.number_input("盈利回撤线 (pp)", min_value=0.0, value=configuration["drawdown_pp"], step=1.0, key=key_prefix + "_dd")
        if st.button("保存纪律线", key=key_prefix + "_save"):
            saved = save_sell_discipline_configuration(
                take_profit_pct=tp,
                stop_loss_pct=sl,
                drawdown_pp=dd,
            )
            render_configuration_save_result(saved, success_message="纪律线已保存。")

    snapshots = PortfolioSnapshotManager().list_snapshots()
    results = build_sell_discipline(holdings, snapshots=snapshots, config=config)
    if not results:
        st.success("当前没有持仓触及止盈 / 止损 / 回撤纪律线。")
        return
    st.warning(str(len(results)) + " 只持仓触及卖出纪律线（同样会出现在“今天”页）")
    rows = [{
        "基金": r["name"] + " (" + r["code"] + ")",
        "信号": "、".join(s["label"] for s in r["signals"]),
        "当前收益": f"{r['current_profit_pct']:+.1f}%",
        "峰值收益": f"{r['peak_profit_pct']:+.1f}%",
        "盈利回撤": f"{r['drawdown_pp']:.1f}pp",
        "纪律事实": r["action"],
    } for r in results]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption("上表只标记是否触及你设定的纪律线；是否卖出/止盈由“今天”页远程 AI 判断。")

    code_to_value = {str(h.get("code", "")): float(h.get("amount", 0) or 0) for h in holdings}
    sim_options = {r["name"] + " (" + r["code"] + ")": r["code"] for r in results}
    sc1, sc2 = st.columns([2, 1])
    with sc1:
        pick = st.selectbox("分批止盈模拟", list(sim_options.keys()), key=key_prefix + "_sim")
    with sc2:
        batches = st.selectbox("分几批", [1, 2, 3, 4], index=2, key=key_prefix + "_batches")
    plan = staged_exit_plan(code_to_value.get(sim_options[pick], 0), batches=batches)
    if plan:
        st.dataframe(pd.DataFrame([
            {"批次": p["batch"], "比例": f"{p['ratio_pct']:.0f}%", "金额": f"{p['amount']:,.0f} 元"} for p in plan
        ]), width="stretch", hide_index=True)
    st.caption("仅为复盘参考的分批模拟，不会自动交易；执行前请自行核对费用和确认时点。")


def render_pre_action_checklist(holdings, portfolio_value, key_prefix="pre_action"):
    from yaoniu_fund.domain.pre_action_checklist import build_pre_action_checklist
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager

    st.markdown("#### 操作前检查清单")
    st.caption("买入 / 补仓 / 卖出前先过一遍纪律：仓位上限、集中度、跟踪计划、卖出纪律，减少临时情绪决策。")
    if not holdings:
        st.info("暂无持仓，添加持仓后可对补仓/卖出做操作前检查。")
        return
    code_to_name = {str(h.get("code", "")): h.get("name", "") for h in holdings}
    options = [c + " - " + (code_to_name[c] or c) for c in code_to_name]

    a1, a2, a3 = st.columns([1, 2, 1])
    with a1:
        action_type = st.selectbox("操作", ["买入", "补仓", "卖出"], key=key_prefix + "_action")
    with a2:
        picked = st.selectbox("基金", options, key=key_prefix + "_fund")
    with a3:
        amount = st.number_input("金额(元)", min_value=0.0, value=1000.0, step=500.0, key=key_prefix + "_amount")
    code = picked.split(" - ")[0]

    if st.button("生成检查清单", key=key_prefix + "_run"):
        from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
        result = build_pre_action_checklist(
            action_type, code, code_to_name.get(code, ""), amount, portfolio_value,
            plans=DecisionPlanManager().list_plans(),
            snapshots=PortfolioSnapshotManager().list_snapshots(),
        )
        if result["warn_count"] == 0:
            st.success(result["verdict"])
        else:
            st.warning(result["verdict"])
        dot = {"pass": "🟢", "warn": "🔴", "info": "⚪"}
        st.dataframe(pd.DataFrame([
            {"检查项": it["name"], "状态": dot.get(it["status"], "") + " " + it["status"], "说明": it["detail"]}
            for it in result["items"]
        ]), width="stretch", hide_index=True)
        st.caption("检查清单只列纪律事实，不会自动交易；买卖结论请结合远程 AI，最终是否操作仍由你决定。")


def render_opportunity_radar(holdings, total_value, key_prefix="opportunity_radar"):
    from yaoniu_fund.domain.opportunity_radar import build_opportunity_radar
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager

    st.markdown("#### 回调 / 仓位空间雷达（事实）")
    st.caption("列出持仓中「有回撤且单只仓位未顶满」的客观事实，供 AI 与复盘使用；不输出是否补仓的结论。")
    snapshots = PortfolioSnapshotManager().list_snapshots()
    candidates = build_opportunity_radar(holdings, snapshots=snapshots, total_value=total_value)
    if not candidates:
        st.info("当前没有「回撤 + 仓位空间」同时满足的持仓事实。")
        return
    rows = [{
        "基金": c["name"] + " (" + c["code"] + ")",
        "账本事实": "、".join(c["signals"]),
        "当前收益": f"{c['profit_pct']:+.1f}%",
        "当前占比": f"{c['weight']:.1f}%",
        "距上限空间": f"{c['room_pp']:.1f}pp",
        "较峰值回撤": f"{c.get('drawdown_pp', 0):.1f}pp",
        "说明": c.get("note") or c.get("action", ""),
    } for c in candidates]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption("是否补仓由远程 AI 判断；本表只列账本算术事实，无本地评分。")


def render_investment_dashboard(key_prefix="dashboard"):
    from yaoniu_fund.domain.dashboard_metrics import build_dashboard_metrics
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager
    from yaoniu_fund.application.review_workflow import ReviewWorkflowManager

    try:
        pv = portfolio_manager.calculate_portfolio_value()
    except Exception as e:
        print(f"仪表盘获取组合市值失败: {e}")
        pv = {}
    snapshots = PortfolioSnapshotManager().list_snapshots()
    history = ReviewWorkflowManager().list_records(limit=500)
    metrics = build_dashboard_metrics(snapshots, history, pv)
    perf = metrics["performance"]
    rq = metrics["review_quality"]
    exposure = metrics["exposure"]

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("累计收益率", f"{perf['cumulative_return_pct']:+.2f}%")
    with c2:
        st.metric("最大回撤", f"{perf['max_drawdown_pct']:.2f}%" if perf["available"] else "积累中")
    with c3:
        st.metric("处理完成率", f"{rq['done_rate_pct']}%", help="已处理 / (已处理+已延后)")
    with c4:
        st.metric("反复触发项", rq["recurring_items"])

    if exposure["categories"]:
        st.caption("风险暴露（按资产大类）")
        st.dataframe(pd.DataFrame([
            {"资产大类": r["category"], "占比": f"{r['weight']:.1f}%"} for r in exposure["categories"]
        ]), width="stretch", hide_index=True)
    st.caption("仪表盘基于本地每日快照和复盘历史，前向积累——使用越久越有参考价值；最大回撤需至少 2 天快照。")


def render_console_status():
    @st.cache_data(ttl=300)
    def _market():
        sentiment = enhanced_analyzer.tech_analyzer.get_market_sentiment()
        valuation = enhanced_analyzer.tech_analyzer.get_valuation_percentile()
        return sentiment, valuation

    sentiment, valuation = _market()
    portfolio_value = portfolio_manager.calculate_portfolio_value()
    profit = float(portfolio_value.get("total_profit", 0) or 0)

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("市场情绪", str(sentiment.get("score", 0)) + "/100", help=sentiment.get("level", ""))
    with c2:
        st.metric("价格分位", str(valuation.get("pe_percentile", 0)) + "%", help=valuation.get("level", ""))
    with c3:
        st.metric("组合市值", f"{portfolio_value.get('total_value', 0):,.0f} 元")
    with c4:
        profit_pct = float(portfolio_value.get("total_profit_pct", 0) or 0)
        tone = portfolio_tone(profit)
        st.markdown(
            '<div class="metric-card">'
            '<div class="metric-label">组合收益</div>'
            '<div class="metric-value ' + tone + '">' + esc(portfolio_signed_number(profit, 0)) + ' 元</div>'
            '<div class="' + tone + '" style="font-size:13px;margin-top:8px;font-weight:700;">'
            + esc(portfolio_signed_number(profit_pct, 2)) + '%</div>'
            '</div>',
            unsafe_allow_html=True,
        )


def render_discipline_overview():
    """Fact counters only — not buy/sell recommendations.

    Counts holdings that trip user-set sell lines / show pullback+room /
    breach risk budget. Whether to act is remote AI's job.
    """
    from yaoniu_fund.domain.opportunity_radar import build_opportunity_radar
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager
    from yaoniu_fund.domain.risk_budget import build_budget_check
    from yaoniu_fund.domain.sell_discipline import build_sell_discipline

    try:
        pv = portfolio_manager.calculate_portfolio_value()
    except Exception as e:
        print(f"卖出纪律获取组合市值失败: {e}")
        pv = {}
    holdings = pv.get("holdings", []) or []
    total = pv.get("total_value", 0)
    if not holdings:
        return
    snapshots = PortfolioSnapshotManager().list_snapshots()
    sells = build_sell_discipline(holdings, snapshots=snapshots)
    opps = build_opportunity_radar(holdings, snapshots=snapshots, total_value=total)
    breaches = build_budget_check(holdings, total)

    d1, d2, d3 = st.columns(3)
    with d1:
        st.metric("触及纪律线（事实）", len(sells))
    with d2:
        st.metric("回撤+仓位空间（事实）", len(opps))
    with d3:
        st.metric("预算超限（事实）", len(breaches))
    st.caption(
        "以上仅为本地阈值计数，不是操作结论。"
        "是否卖出/补仓请只看上方「AI 今日决策单」；明细在「我的组合 / 本地事实」。"
    )


@st.fragment
def _render_advisor_action_card(
        a, idx, key_prefix, reverse_actions, action_labels, total,
        decision_id="", expanded=False):
    """Render one AI action with handle / writeback / plan buttons."""
    from yaoniu_fund.application.decision_action_history import ACTION_LABELS, DecisionActionHistoryManager

    title = f"{a['icon']} {a['kind_label']} · {a['name']} — {a['headline']}"
    with st.expander(title, expanded=expanded):
        st.caption("可信度：" + _confidence_badge_text(a))
        if a.get("reason"):
            reason_text = a["reason"]
            if "[AI 决策大脑]" in reason_text or "[AI 综合判断]" in reason_text:
                st.markdown(f"**判断依据** 🤖：{reason_text}")
            else:
                st.markdown(f"**判断依据**：{reason_text}")
        if a.get("detail"):
            st.markdown(f"**基金体检**：{a['detail']}")
        if a.get("amount_text"):
            st.markdown(f"**操作方案**：{a['amount_text']}")
        if a.get("risk_note"):
            st.caption(f"风险提醒：{a['risk_note']}")
        action_key_base = f"{key_prefix}_{a['kind']}_{a.get('code', '')}_{idx}"
        default_label = ACTION_LABELS.get("skipped", action_labels[0] if action_labels else "")
        choice_label = st.selectbox(
            "处理动作",
            action_labels,
            index=action_labels.index(default_label) if default_label in action_labels else 0,
            key=action_key_base + "_choice",
        )
        selected_action = reverse_actions.get(choice_label, "skipped")
        executed_amount = 0.0
        if selected_action == "executed":
            executed_amount = st.number_input(
                "实际执行金额",
                min_value=0.0,
                value=float(a.get("amount") or 0.0),
                step=100.0,
                key=action_key_base + "_amount",
            )
        render_execution_impact_preview(
            a,
            total,
            executed_amount=executed_amount if selected_action == "executed" else None,
        )
        note_placeholder = "记录你为什么这么处理，后续复盘会一起展示"
        if selected_action == "review_later":
            note_placeholder = "例如：7 天后看净值、仓位和 AI 结论是否变化"
        elif selected_action == "disagreed":
            note_placeholder = "例如：不同意的原因，或你手动判断的关键依据"
        elif selected_action == "planned":
            st.caption("保存处理记录后，也可以点「加入跟踪计划」让系统后续提醒复盘。")
        user_note = st.text_input(
            "处理备注",
            placeholder=note_placeholder,
            key=action_key_base + "_note",
        )
        writeback = False
        actual_nav = None
        actual_shares = None
        if selected_action == "executed" and a.get("kind") == "dca":
            st.info(
                "这里仅记录你如何处理 AI 建议，不会写入定投成交。"
                "请到“我的组合”的定投确认中心，按具体计划日核对真实净值或份额。"
            )
            if st.button("去定投确认", key=action_key_base + "_open_dca_confirmation"):
                request_navigation("我的组合")
        if selected_action == "executed" and a.get("kind") in {
            "stop_loss", "take_profit", "drawdown", "add", "buy_new", "sell", "reduce",
            "trial_buy", "watch_buy",
        }:
            writeback = st.checkbox(
                "同时写回本地持仓（推荐）",
                value=True,
                key=action_key_base + "_writeback",
                help="按真实成交金额与净值/份额更新本地持仓。不会对接支付宝下单，也不会使用最新净值冒充成交。",
            )
            if writeback:
                st.caption("写回必须核对交易平台成交事实：金额 +（成交净值 或 确认份额）。")
                fact_mode = st.radio(
                    "成交口径",
                    ["按成交净值计算份额", "按确认份额反算净值"],
                    horizontal=True,
                    key=action_key_base + "_fact_mode",
                )
                if fact_mode == "按成交净值计算份额":
                    actual_nav = st.number_input(
                        "实际成交净值",
                        min_value=0.0,
                        value=0.0,
                        step=0.0001,
                        format="%.4f",
                        key=action_key_base + "_actual_nav",
                    )
                    actual_shares = None
                else:
                    actual_shares = st.number_input(
                        "平台确认份额",
                        min_value=0.0,
                        value=0.0,
                        step=0.0001,
                        format="%.4f",
                        key=action_key_base + "_actual_shares",
                    )
                    actual_nav = None
                from yaoniu_fund.application.decision_execution_service import preview_decision_writeback

                preview = preview_decision_writeback(
                    a,
                    executed_amount,
                    actual_nav=actual_nav if actual_nav and actual_nav > 0 else None,
                    actual_shares=actual_shares if actual_shares and actual_shares > 0 else None,
                )
                if preview.get("ok"):
                    st.info(preview.get("headline") or "预览就绪")
                    st.caption("同一 AI 决策和成交事实重复提交时会自动去重，不会重复修改持仓。")
                elif actual_nav or actual_shares:
                    st.warning(str(preview.get("error") or "成交事实不完整"))
        resolved_amount = _resolve_executed_amount(selected_action, executed_amount)
        writeback_intent = None
        if writeback:
            from yaoniu_fund.application.decision_execution_service import build_decision_execution_intent

            seed_intent = build_decision_execution_intent(
                a,
                resolved_amount,
                actual_nav=actual_nav if actual_nav and actual_nav > 0 else None,
                actual_shares=actual_shares if actual_shares and actual_shares > 0 else None,
                decision_id=decision_id,
            )
            if seed_intent.get("ok"):
                intent_nonce = st.session_state.get(seed_intent["state_key"], 0)
                writeback_intent = build_decision_execution_intent(
                    a,
                    resolved_amount,
                    actual_nav=actual_nav if actual_nav and actual_nav > 0 else None,
                    actual_shares=actual_shares if actual_shares and actual_shares > 0 else None,
                    decision_id=decision_id,
                    nonce=intent_nonce,
                )
        if st.button("保存处理记录", key=action_key_base + "_save", type="primary"):
            from yaoniu_fund.application.decision_execution_service import persist_decision_handling

            result = persist_decision_handling(
                a,
                user_action=selected_action,
                executed_amount=resolved_amount,
                user_note=user_note,
                portfolio_total=total,
                writeback=writeback,
                portfolio_manager=portfolio_manager,
                history_manager=DecisionActionHistoryManager(),
                actual_nav=actual_nav if writeback and actual_nav and actual_nav > 0 else None,
                actual_shares=actual_shares if writeback and actual_shares and actual_shares > 0 else None,
                transaction_id=(writeback_intent or {}).get("transaction_id"),
            )
            if result.get("duplicate"):
                st.info("今天已经保存过相同的处理动作了。")
            elif not result.get("ok"):
                st.error("处理未保存：" + str(result.get("error") or "未知错误"))
            else:
                msg = "该成交已写回，本次重复提交未再次记账。" if result.get("idempotent") else "已保存处理记录。"
                applied = result.get("applied") or {}
                if writeback_intent and applied.get("ok"):
                    st.session_state[writeback_intent["state_key"] + "_completed"] = writeback_intent["transaction_id"]
                if applied.get("ok"):
                    from yaoniu_fund.ui.ux_helpers import format_writeback_ledger

                    before = result.get("before_holding") or {}
                    before_snap = {
                        "shares": before.get("shares"),
                        "cost": before.get("cost"),
                    }
                    after = result.get("after_holding") or {}
                    if applied.get("ok") and after and applied.get("cost") is None:
                        applied = dict(applied)
                        applied["cost"] = after.get("cost")
                        applied["shares"] = after.get("shares", applied.get("shares"))
                    ledger = format_writeback_ledger(
                        before_snap, applied, kind=a.get("kind_label") or a.get("kind"), amount=resolved_amount,
                    )
                    if ledger.get("ok"):
                        msg += " " + ledger["headline"]
                        st.success(msg)
                        st.code("\n".join(ledger.get("lines") or []), language=None)
                        st.cache_data.clear()
                    else:
                        st.success(msg)
                else:
                    st.success(msg)
                # Money-critical: skip/disagree/execute must invalidate today's AI
                # decision cache so the next load respects updated memory.
                try:
                    from yaoniu_fund.infrastructure.providers.ai_provider import clear_ai_response_cache
                    clear_ai_response_cache("daily:")
                except Exception:
                    pass
                if selected_action in ("skipped", "disagreed", "executed"):
                    st.caption("已刷新今日决策缓存，下次生成会参考你的处理。")
        if writeback_intent and writeback_intent.get("ok"):
            completion_key = writeback_intent["state_key"] + "_completed"
            if st.session_state.get(completion_key) == writeback_intent["transaction_id"]:
                st.caption("当前成交意图已完成；再次点保存只会返回原交易，不会重复记账。")
                if st.button(
                        "确实是另一笔相同成交",
                        key=writeback_intent["state_key"] + "_new",
                        help="仅当交易平台确实产生了另一笔独立成交时使用。",
                ):
                    st.session_state[writeback_intent["state_key"]] = writeback_intent["nonce"] + 1
                    st.session_state.pop(completion_key, None)
                    st.rerun()
        if a.get("code"):
            plan_key = f"{key_prefix}_plan_{a['kind']}_{a['code']}_{idx}"
            saved_plan_key = plan_key + "_saved"
            if st.button(
                "加入跟踪计划",
                key=plan_key,
                help="存为 AI 决策计划，后续按收益率/回撤/仓位提醒复盘（不自动交易）。",
            ):
                from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
                saved = DecisionPlanManager().add_plan_from_action(a)
                if saved:
                    st.session_state[saved_plan_key] = (
                        f"已加入跟踪计划：{saved['decision_label']} · {a['name']}。"
                    )
                else:
                    st.info("该基金已有同类进行中的跟踪计划，无需重复添加。")
            if st.session_state.get(saved_plan_key):
                st.success(st.session_state[saved_plan_key])
                if st.button("打开复盘计划", key=saved_plan_key + "_open"):
                    st.session_state.pop(saved_plan_key, None)
                    request_navigation(
                        "工具箱",
                        workspace_target_key=TOOLS_TARGET_TAB_KEY,
                        subpage="复盘计划",
                    )
        if a.get("sources"):
            st.caption("来源：" + "、".join(a["sources"]))


def render_ai_investment_advisor(key_prefix="console_advisor"):
    """AI 投资顾问 / 今日决策单：本地只汇总事实包，远程 AI 输出统一行动清单。"""
    from yaoniu_fund.application.decision_action_history import ACTION_LABELS, DecisionActionHistoryManager
    from yaoniu_fund.application.investment_advisor import build_daily_advisor
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager
    from yaoniu_fund.domain.risk_budget import RiskBudgetManager, build_budget_check
    from yaoniu_fund.infrastructure.providers.ai_provider import AIConfigManager

    try:
        pv = portfolio_manager.calculate_portfolio_value()
    except Exception as e:
        print(f"投资顾问获取组合市值失败: {e}")
        pv = {}
    holdings = pv.get("holdings", []) or []
    # User-curated watchlist only (no market auto opportunity / starter scan).
    watch_candidates = _load_watch_candidates_for_allocation()

    st.caption("聚焦已有持仓和个人观察列表；不自动扫描全市场新基金。")
    invest_amount = float(st.session_state.get(key_prefix + "_confirmed_amount", 0.0) or 0.0)
    ai_config = AIConfigManager().load()
    ai_status = ai_decision_status(ai_config)
    should_fetch_decision_context = ai_status["enabled"] and bool(holdings or watch_candidates)
    if not ai_status["enabled"]:
        render_ai_decision_status(ai_config)
    render_cold_start_guide(ai_enabled=ai_status["enabled"], has_holdings=bool(holdings))

    refresh_col1, refresh_col2, refresh_col3 = st.columns([2.2, 1.0, 1.0])
    with refresh_col1:
        st.caption("数据更新与重新问 AI 是两件事；净值通常为 T+1，盘中使用相关指数/ETF 代理。")
    with refresh_col2:
        force_refresh = st.button("重新问 AI", key=key_prefix + "_force_refresh", type="secondary")
    with refresh_col3:
        refresh_session = st.button(
            "更新盘中数据",
            key=key_prefix + "_refresh_session",
            help="强制重拉相关指数、ETF 与美股代理，不会伪造基金实时净值。",
        )
    with st.expander("高级上下文设置", expanded=False):
        st.checkbox(
            "极速模式",
            value=st.session_state.get(key_prefix + "_lean_context", True),
            key=key_prefix + "_lean_context",
            help="默认开启以减少新闻和资金流请求；关闭后下一次重新问 AI 会带更完整上下文。",
        )
    if refresh_session:
        st.session_state[key_prefix + "_session_force"] = True
        st.rerun()
    if force_refresh:
        try:
            from yaoniu_fund.infrastructure.providers.ai_provider import clear_ai_response_cache
            clear_ai_response_cache("daily:")
        except Exception:
            pass
        st.session_state[key_prefix + "_force_once"] = True
        st.session_state[key_prefix + "_session_force"] = True
        st.cache_data.clear()
        st.rerun()

    if ui_on("console_guide"):
        render_beginner_decision_steps(
            has_holdings=bool(holdings),
            has_invest_amount=invest_amount > 0,
            ai_enabled=ai_status["enabled"],
        )

    scan_timed_out = False  # kept for panel signature; market auto-scan disabled
    new_candidates = []  # no daily market opportunity injection

    @st.cache_data(ttl=300, show_spinner=False)
    def _advisor_market():
        sentiment = enhanced_analyzer.tech_analyzer.get_market_sentiment()
        valuation = enhanced_analyzer.tech_analyzer.get_valuation_percentile()
        return {
            "sentiment_score": sentiment.get("score", 0),
            "sentiment_level": sentiment.get("level", ""),
            "valuation_percentile": valuation.get("pe_percentile", 0),
            "valuation_level": valuation.get("level", ""),
        }

    snapshots = PortfolioSnapshotManager().list_snapshots()
    total = pv.get("total_value", 0)
    risk_manager = RiskBudgetManager()
    progress = st.progress(0, text="① 读取市场温度…")
    if should_fetch_decision_context:
        try:
            market = _advisor_market()
        except Exception:
            market = None
    else:
        market = None
    progress.progress(25, text="② 检查仓位与纪律事实…")
    breaches = build_budget_check(holdings, total, manager=risk_manager) if holdings else []
    reverse_actions = {label: key for key, label in ACTION_LABELS.items()}
    action_labels = list(ACTION_LABELS.values())

    # Context for AI: lean by default (personal daily speed); full optional.
    lean_context = bool(st.session_state.get(key_prefix + "_lean_context", True))
    progress.progress(45, text="③ 组装市场读数…" if lean_context else "③ 拉取资金流 / 新闻 / 估值…")
    with st.spinner("极速模式：只带市场温度与持仓分析…" if lean_context else "正在获取市场资金流、新闻和估值…"):
        _top_holding = holdings[0] if holdings else {}
        _top_code = str(_top_holding.get("code", ""))
        _top_name = _top_holding.get("name", "") or _top_code
        _top_analysis = {}
        if _top_code and should_fetch_decision_context:
            try:
                _top_analysis = cached_fund_analysis(_top_code) or {}
            except Exception:
                _top_analysis = {}
        _daily_fund_flow = {}
        _daily_market_attr = {}
        _daily_val_heat = {}
        _daily_news = {}
        if not lean_context and should_fetch_decision_context:
            try:
                from yaoniu_fund.infrastructure.providers.earnings_report import get_earnings_report
                from yaoniu_fund.infrastructure.providers.fund_flow import (
                    get_individual_fund_flow,
                    get_market_fund_flow,
                )
                _daily_fund_flow = get_market_fund_flow()
            except Exception:
                _daily_fund_flow = {}
            _daily_extra = []
            _top_holdings = (_top_analysis.get('holdings_analysis') or {}).get('top5') or []
            if _top_holdings:
                _stk_code = str(_top_holdings[0].get('code', '')).strip()
                _stk_name = str(_top_holdings[0].get('name', '')).strip()
                if _stk_code.isdigit() and len(_stk_code) == 6:
                    try:
                        _mkt = "sh" if _stk_code.startswith("6") else "sz"
                        _indiv = get_individual_fund_flow(_stk_code, _mkt)
                        if _indiv.get("available"):
                            _daily_extra.append("重仓股" + _stk_name + "：" + _indiv["headline"])
                    except Exception:
                        pass
                    try:
                        _earn = get_earnings_report(_stk_code)
                        if _earn.get("available"):
                            _daily_extra.append("重仓股" + _stk_name + " 业绩：" + _earn["headline"])
                    except Exception:
                        pass
            if _daily_extra and _daily_fund_flow.get("available"):
                _daily_fund_flow = dict(_daily_fund_flow)
                _daily_fund_flow["headline"] = _daily_fund_flow.get("headline", "") + " " + " ".join(_daily_extra)
            elif _daily_extra:
                _daily_fund_flow = {"available": True, "headline": " ".join(_daily_extra)}
            try:
                from yaoniu_fund.application.analysis.market_attribution import get_market_attribution
                _daily_market_attr = get_market_attribution(
                    _top_name, _top_code, _top_holding,
                    holdings_analysis=_top_analysis.get('holdings_analysis'),
                    market_fund_flow=_daily_fund_flow,
                )
            except Exception:
                _daily_market_attr = {}
            try:
                from yaoniu_fund.application.analysis.valuation_heat import get_valuation_heat
                _daily_val_heat = get_valuation_heat(
                    _top_name, _top_code,
                    themes=_daily_market_attr.get('themes'),
                    sentiment_provider=enhanced_analyzer.tech_analyzer.get_market_sentiment,
                    valuation_provider=enhanced_analyzer.tech_analyzer.get_valuation_percentile,
                )
            except Exception:
                _daily_val_heat = {}
            try:
                from yaoniu_fund.application.analysis.news_attribution import get_news_attribution
                _daily_news = get_news_attribution(
                    _top_name, _top_code,
                    market_attribution=_daily_market_attr,
                    holdings_analysis=_top_analysis.get('holdings_analysis'),
                    ai_config=ai_config,
                    tag_direction=True,
                )
            except Exception:
                _daily_news = {}
            ext_ctx = _gather_extended_advisor_context()
        elif should_fetch_decision_context:
            # Lean: still pass a thin valuation heat if cheap/local.
            try:
                from yaoniu_fund.application.analysis.valuation_heat import get_valuation_heat
                _daily_val_heat = get_valuation_heat(
                    _top_name, _top_code,
                    themes=None,
                    sentiment_provider=enhanced_analyzer.tech_analyzer.get_market_sentiment,
                    valuation_provider=enhanced_analyzer.tech_analyzer.get_valuation_percentile,
                )
            except Exception:
                _daily_val_heat = {}
            ext_ctx = {}
        else:
            ext_ctx = {}
        # Session / intraday proxies (related-set only). Always for pre-15:00 decisions.
        session_force = bool(st.session_state.pop(key_prefix + "_session_force", False))
        try:
            from yaoniu_fund.application.session_market import build_session_snapshot
            _session = build_session_snapshot(
                holdings=holdings,
                watch_candidates=watch_candidates,
                force_refresh=session_force,
                fetch_market=should_fetch_decision_context,
            )
        except Exception as _sess_exc:
            _session = {"available": False, "error": str(_sess_exc)[:120], "clock": {}}

        _daily_advisor_ctx = {
            "market_attribution": _daily_market_attr,
            "valuation_heat": _daily_val_heat,
            "news_attribution": _daily_news,
            "fund_flow": _daily_fund_flow,
            "session": _session,
            "data_quality": build_current_decision_quality(
                portfolio_value=pv,
                fund_analysis=_top_analysis,
                market_attribution=_daily_market_attr,
                valuation_heat=_daily_val_heat,
                news_attribution=_daily_news,
            ),
            **ext_ctx,
        }

    progress.progress(70, text="④ 组装事实包并请求远程 AI…")
    with st.spinner("正在汇总持仓+公开重仓暴露+盘中代理并请求 AI 决策大脑…"):
        advisor = build_daily_advisor(
            pv,
            snapshots=snapshots,
            advice_style=get_current_advice_style(),
            risk_manager=risk_manager,
            watch_candidates=watch_candidates,  # user-added watch only
            new_candidates=None,  # no market auto-recommend / starter scan
            invest_amount=invest_amount,
            analyze_fn=cached_fund_analysis if should_fetch_decision_context else None,
            market=market,
            budget_breaches=breaches,
            ai_config=ai_config,
            top_buy=20,  # only caps user watchlist size in fact pack; not market scan
            advisor_context=_daily_advisor_ctx,
        )
    progress.progress(100, text="⑤ 完成")
    progress.empty()
    # Prefer exposure-aligned session from fact pack (related ETFs from holdings, not name only).
    _session_for_desk = (
        (advisor or {}).get("session")
        or ((advisor or {}).get("fact_pack") or {}).get("session")
        or _daily_advisor_ctx.get("session")
        or {}
    )
    if st.session_state.pop(key_prefix + "_force_once", None):
        st.success("已强制重新请求远程 AI（未走今日缓存）。")

    if not holdings and not advisor["actions"] and not advisor["holds"]:
        st.info(
            "还没有持仓。请先在「我的组合」录入持仓；"
            "若只想分析某只看好的基金，请到「基金研究」输入代码问 AI 能不能买。"
            "系统不再每日自动扫描市场新基推荐。"
        )
        mc = advisor.get("market")
        if mc:
            e1, e2 = st.columns(2)
            e1.metric("市场情绪", f"{mc['sentiment_score']:.0f}/100", help=mc.get("sentiment_level", ""))
            e2.metric("价格分位", f"{mc['valuation_percentile']:.0f}%", help=mc.get("valuation_level", ""))
            st.caption(("⚠️ " if mc.get("overheated") else "") + mc.get("note", ""))
        st.caption(advisor["data_scope"])
        return

    data_quality = advisor.get("data_quality") or _daily_advisor_ctx.get("data_quality") or {}
    if advisor.get("decision_source") == "ai_unavailable":
        from yaoniu_fund.ui.ux_helpers import classify_ai_pause_reason

        st.error(advisor.get("headline") or "AI 不可用，已暂停买卖结论。")
        diagnosis = classify_ai_pause_reason(advisor.get("pause_reason"))
        st.warning("诊断：" + diagnosis.get("label", "") + " — " + diagnosis.get("tip", ""))
        if diagnosis.get("raw"):
            with st.expander("原始错误（便于对照）", expanded=False):
                st.code(str(diagnosis.get("raw"))[:500], language=None)
        retry_c1, retry_c2 = st.columns([1, 2])
        with retry_c1:
            if st.button("一键重试（清缓存并重新请求）", type="primary", key=key_prefix + "_retry_ai"):
                try:
                    from yaoniu_fund.infrastructure.providers.ai_provider import clear_ai_response_cache
                    clear_ai_response_cache("daily:")
                except Exception:
                    pass
                st.session_state[key_prefix + "_force_once"] = True
                st.cache_data.clear()
                st.rerun()
        with retry_c2:
            st.caption("仍失败 → 设置 / AI 设置检查 Key、模型与远程开关。")
        # Still show holds facts when paused
        if advisor.get("holds"):
            st.caption("以下仅为持仓事实（非买卖建议）：")
    else:
        render_advisor_focus_summary(advisor, data_quality, scan_timed_out=scan_timed_out)
        st.caption(advisor.get("headline") or "")
    if data_quality:
        st.caption(
            "数据可信度："
            + str(data_quality.get("label", "中可信"))
            + " "
            + str(data_quality.get("score", ""))
            + "/100；"
            + str(data_quality.get("summary", ""))
        )
    # Amount sizing is secondary to the primary decision, so it appears afterwards.
    needs_sizing = bool(advisor.get("needs_amount") or invest_amount > 0) and bool(holdings)
    if needs_sizing:
        with st.form(key_prefix + "_amount_form"):
            amount_value = st.number_input(
                "本次可投入资金",
                min_value=0.0,
                value=float(invest_amount),
                step=1000.0,
                key=key_prefix + "_amount_input",
                help="用于对已有持仓加仓生成金额方案；新基请到基金研究单独分析。",
            )
            submitted_amount = st.form_submit_button("生成金额方案", type="primary")
            if submitted_amount:
                st.session_state[key_prefix + "_confirmed_amount"] = float(amount_value or 0.0)
                st.cache_data.clear()
                st.rerun()
        if invest_amount > 0:
            st.success("已按 " + f"{invest_amount:,.0f}" + " 元生成加仓金额方案。")
            render_advisor_allocation_plan(advisor.get("allocation_plan"))
    with st.expander("市场读数与数据状态（可选）", expanded=False):
        render_session_desk(_session_for_desk, key_prefix=key_prefix, compact=True)
        mc = advisor.get("market")
        if mc:
            s1, s2, s3 = st.columns(3)
            s1.metric("市场情绪", f"{mc['sentiment_score']:.0f}/100", help=mc.get("sentiment_level", ""))
            s2.metric("价格分位", f"{mc['valuation_percentile']:.0f}%", help=mc.get("valuation_level", ""))
            s3.metric("仓位超限", advisor.get("breach_count", 0))
            st.caption(("⚠️ " if mc.get("overheated") else "") + mc.get("note", ""))
        render_data_transparency_panel(
            advisor,
            data_quality,
            _daily_advisor_ctx,
            scan_timed_out=scan_timed_out,
            wrap=False,
        )
    counts = advisor["counts"]
    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("止盈/止损", counts["sell"])
    m2.metric("加仓", counts["add"])
    m3.metric("定投", counts["dca"])
    m4.metric("候选买入", counts["buy"])
    m5.metric("观察候选", counts.get("watch", 0))
    m6.metric("AI持有 / 待判断", str(counts["hold"]) + " / " + str(counts.get("pending", 0)))

    actions = advisor["actions"]
    if actions:
        primary = actions[0]
        secondary = actions[1:]
        st.markdown("##### 今日首要动作（处理）")
        _render_advisor_action_card(
            primary, 0, key_prefix, reverse_actions, action_labels, total,
            decision_id=advisor.get("generated_at") or "", expanded=True,
        )
        if secondary:
            with st.expander(f"还有 {len(secondary)} 条次要动作（可展开）", expanded=False):
                rows = [{
                    "AI动作": f"{a['icon']} {a['kind_label']}",
                    "基金": f"{a['name']}（{a['code']}）" if a["code"] else a["name"],
                    "AI结论": a["headline"],
                    "优先级": _ADVISOR_PRIORITY_CN.get(a["priority"], a["priority"]),
                } for a in secondary]
                st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
                for idx, a in enumerate(secondary, start=1):
                    _render_advisor_action_card(
                        a, idx, key_prefix, reverse_actions, action_labels, total,
                        decision_id=advisor.get("generated_at") or "", expanded=False,
                    )
    elif advisor.get("decision_source") == "ai":
        if not counts.get("pending"):
            st.caption("AI 当前没有要求处理的操作。")

    # AI-confirmed holds and locally detected coverage gaps are distinct.
    ai_holds = [h for h in (advisor.get("holds") or []) if h.get("kind") == "hold"]
    pending_holds = [h for h in (advisor.get("holds") or []) if h.get("kind") == "pending_ai"]
    if advisor.get("decision_source") == "ai" and ai_holds:
        with st.expander(f"AI 明确判断持有 {len(ai_holds)} 只", expanded=False):
            hold_rows = [{
                "基金": f"{h['name']}（{h['code']}）",
                "结论": h.get("headline"),
                "收益%": h.get("profit_pct"),
            } for h in ai_holds]
            st.dataframe(pd.DataFrame(hold_rows), width="stretch", hide_index=True)
    if pending_holds:
        if advisor.get("decision_source") == "ai":
            pending_message = (
                "本次 AI 响应未覆盖 " + str(len(pending_holds))
                + " 只持仓；这些不是持有结论。请重新生成或逐只追问 AI。"
            )
        else:
            pending_message = (
                "AI 当前不可用，" + str(len(pending_holds))
                + " 只持仓均待判断；本地没有代填持有或买卖结论。"
            )
        st.warning(pending_message)
        with st.expander(f"待 AI 判断 {len(pending_holds)} 只", expanded=False):
            pending_rows = [{
                "基金": f"{h['name']}（{h['code']}）",
                "状态": h.get("headline"),
                "来源": "本地事实包",
            } for h in pending_holds]
            st.dataframe(pd.DataFrame(pending_rows), width="stretch", hide_index=True)

    render_due_reviews_and_winrate()
    render_backup_reminder()
    st.caption(advisor["data_scope"])


def show_decision_action_history():
    from yaoniu_fund.application.decision_action_history import ACTION_LABELS, DecisionActionHistoryManager

    st.markdown("### 决策历史")
    st.caption("仅保存本地处理记录，用于复盘，不自动交易。")

    manager = DecisionActionHistoryManager()
    reverse_actions = {label: key for key, label in ACTION_LABELS.items()}

    filter_col1, filter_col2, filter_col3 = st.columns(3)
    with filter_col1:
        fund_code = st.text_input("基金代码", key="decision_history_fund_code").strip()
    with filter_col2:
        action_label = st.selectbox(
            "用户动作",
            ["全部"] + list(ACTION_LABELS.values()),
            key="decision_history_action",
        )
    with filter_col3:
        date_range = st.selectbox(
            "时间范围",
            ["全部", "今天", "近7天", "近30天"],
            key="decision_history_range",
        )

    start_date = None
    end_date = None
    today = datetime.now().date()
    if date_range == "今天":
        start_date = str(today)
        end_date = str(today)
    elif date_range == "近7天":
        start_date = str(today - pd.Timedelta(days=6))
        end_date = str(today)
    elif date_range == "近30天":
        start_date = str(today - pd.Timedelta(days=29))
        end_date = str(today)

    records = manager.list_records(
        fund_code=fund_code or None,
        user_action=reverse_actions.get(action_label) if action_label != "全部" else None,
        start_date=start_date,
        end_date=end_date,
    )
    rows = build_decision_history_rows(records)
    if rows:
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    else:
        st.info("暂无符合条件的决策历史记录。")


def show_console_workspace():
    render_console_workspace(
        {
            "advisor": lambda: render_ai_investment_advisor(key_prefix="console_advisor"),
            "ledger": render_console_status,
            "discipline": render_discipline_overview,
            "daily_review": lambda: render_daily_review_workflow(key_prefix="console_workflow", compact=False),
            "pre_action": lambda: render_pre_action_simulator(key_prefix="console_pre_action"),
            "periodic_review": lambda: render_periodic_review(key_prefix="console_periodic"),
            "decision_review": lambda: render_decision_review_dashboard(key_prefix="console_decision_review"),
            "data_health": lambda: render_data_health(key_prefix="console_health"),
            "investment_dashboard": lambda: render_investment_dashboard(key_prefix="console_dashboard"),
            "report_export": lambda: render_report_export(key_prefix="console_report"),
            "market_dashboard": show_dashboard,
        },
        ui_on,
    )


def show_research_workspace():
    render_research_workspace(
        {
            "fund_analyzer": show_fund_analyzer,
            "personal_watchlist": show_personal_watchlist,
            "fund_compare": show_fund_compare,
        },
        ui_on,
    )


def show_tools_workspace():
    render_tools_workspace({
        "valuation_alert": show_valuation_alert,
        "decision_plan_tracker": show_decision_plan_tracker,
        "decision_history": show_decision_action_history,
        "system_alerts": lambda: render_system_alerts(key_prefix="tools_alerts"),
        "dca_calculator": show_dca_calculator,
        "custom_alert_rules": show_custom_alert_rules,
    })


def show_settings_workspace():
    render_settings_workspace(
        {
            "ai_settings": show_ai_settings,
            "ui_settings": show_ui_settings,
            "email_settings": show_email_settings,
            "backup_restore": show_backup_restore_settings,
            "local_governance": render_local_data_governance,
            "beginner_guide": show_beginner_guide,
        },
        ui_on,
    )


if not YAONIU_IMPORT_ONLY:
    dispatch_page(
        page,
        {
            "操作台": show_console_workspace,
            "我的组合": show_portfolio,
            "基金研究": show_research_workspace,
            "工具箱": show_tools_workspace,
            "设置": show_settings_workspace,
        },
    )
