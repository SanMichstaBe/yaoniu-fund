"""
Review report export application helpers.

The exporter turns the local portfolio snapshot and AI decision plan workbench
into portable Excel and HTML artifacts for weekly/monthly review.
"""

from datetime import datetime
from html import escape
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

DATA_SCOPE = (
    "本报告基于本地持仓、最新可用基金净值、AI 决策计划和复盘条件生成；"
    "基金净值通常为 T+1 口径，不包含盘中实时行情、自动交易、实时新闻或政策事件。"
)


def build_review_report_context(portfolio_value, plans, workbench, generated_at=None, action_workflow=None):
    portfolio_value = portfolio_value or {}
    plans = plans or []
    workbench = workbench or {"summary": {}, "items": []}
    generated_at = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    holdings = portfolio_value.get("holdings", []) or []
    summary = workbench.get("summary", {}) or {}
    return {
        "generated_at": generated_at,
        "portfolio": {
            "total_cost": _to_float(portfolio_value.get("total_cost")),
            "total_value": _to_float(portfolio_value.get("total_value")),
            "total_profit": _to_float(portfolio_value.get("total_profit")),
            "total_profit_pct": _to_float(portfolio_value.get("total_profit_pct")),
            "daily_profit": _to_float(portfolio_value.get("daily_profit")),
            "daily_profit_pct": _to_float(portfolio_value.get("daily_profit_pct")),
            "holding_count": len(holdings),
        },
        "holdings": [_normalize_holding(row) for row in holdings],
        "review_summary": {
            "triggered": int(summary.get("triggered", 0) or 0),
            "watching": int(summary.get("watching", 0) or 0),
            "active": int(summary.get("active", 0) or 0),
            "handled": int(summary.get("handled", 0) or 0),
            "snoozed": int(summary.get("snoozed", 0) or 0),
            "missing_holding": int(summary.get("missing_holding", 0) or 0),
            "paused": int(summary.get("paused", 0) or 0),
            "completed": int(summary.get("completed", 0) or 0),
            "total": int(summary.get("total", len(plans)) or 0),
        },
        "review_items": [dict(item) for item in workbench.get("items", []) or []],
        "plans": [_normalize_plan(plan) for plan in plans],
        "action_workflow": action_workflow or {"summary": {}, "items": []},
        "data_scope": DATA_SCOPE,
    }


def build_review_report_html(context):
    context = context or {}
    portfolio = context.get("portfolio", {})
    review_summary = context.get("review_summary", {})
    review_items = context.get("review_items", [])
    holdings = context.get("holdings", [])
    plans = context.get("plans", [])
    action_workflow = context.get("action_workflow", {}) or {}

    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>要牛基金复盘报告</title>"
        "<style>"
        "body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#172033;background:#f6f8fb;margin:0;padding:28px;}"
        "h1{font-size:24px;margin:0 0 6px;}h2{font-size:17px;margin:24px 0 10px;}p{line-height:1.6;}"
        ".muted{color:#64748b;font-size:13px}.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:18px 0;}"
        ".card{background:white;border:1px solid #e2e8f0;border-radius:8px;padding:12px}.label{font-size:12px;color:#64748b}.value{font-size:20px;font-weight:750;margin-top:6px;}"
        "table{width:100%;border-collapse:collapse;background:white;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;margin-bottom:16px;}"
        "th,td{border-bottom:1px solid #e2e8f0;padding:9px 10px;text-align:left;font-size:13px;}th{background:#f8fafc;color:#475569;font-weight:700;}"
        ".high{color:#b91c1c;font-weight:700}.medium{color:#92400e;font-weight:700}.normal{color:#334155}.scope{background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;padding:12px;color:#7c2d12;}"
        "</style></head><body>"
        "<h1>要牛基金复盘报告</h1>"
        "<div class='muted'>生成时间：" + _html(context.get("generated_at", "")) + "</div>"
        + _summary_cards(portfolio, review_summary)
        + _section_table("今日行动清单", _workflow_headers(), [_workflow_row(item) for item in action_workflow.get("items", [])])
        + _section_table("今日复盘队列", _review_headers(), [_review_row(item) for item in review_items])
        + _section_table("当前持仓", _holding_headers(), [_holding_row(item) for item in holdings])
        + _section_table("AI 决策计划", _plan_headers(), [_plan_row(item) for item in plans])
        + "<h2>数据边界</h2><div class='scope'>" + _html(context.get("data_scope", DATA_SCOPE)) + "</div>"
        "</body></html>"
    )


def build_review_report_xlsx(context):
    context = context or {}
    wb = Workbook()
    ws = wb.active
    ws.title = "概览"

    _write_title(ws, "要牛基金复盘报告")
    ws.append(["生成时间", context.get("generated_at", "")])
    ws.append(["数据边界", context.get("data_scope", DATA_SCOPE)])
    ws.append([])

    portfolio = context.get("portfolio", {})
    review_summary = context.get("review_summary", {})
    _append_table(ws, ["指标", "数值"], [
        ["总成本", portfolio.get("total_cost", 0)],
        ["总市值", portfolio.get("total_value", 0)],
        ["总收益", portfolio.get("total_profit", 0)],
        ["收益率", _fmt_pct(portfolio.get("total_profit_pct", 0))],
        ["最近净值日收益", portfolio.get("daily_profit", 0)],
        ["最近净值日收益率", _fmt_pct(portfolio.get("daily_profit_pct", 0))],
        ["持仓数量", portfolio.get("holding_count", 0)],
        ["已触发复盘", review_summary.get("triggered", 0)],
        ["继续观察", review_summary.get("watching", 0)],
        ["活跃计划", review_summary.get("active", 0)],
        ["已处理计划", review_summary.get("handled", 0)],
        ["已延后计划", review_summary.get("snoozed", 0)],
        ["未匹配持仓", review_summary.get("missing_holding", 0)],
    ])

    _write_sheet(wb, "复盘队列", _review_headers(), [_review_row(item) for item in context.get("review_items", [])])
    _write_sheet(wb, "今日行动", _workflow_headers(), [_workflow_row(item) for item in (context.get("action_workflow", {}) or {}).get("items", [])])
    _write_sheet(wb, "当前持仓", _holding_headers(), [_holding_row(item) for item in context.get("holdings", [])])
    _write_sheet(wb, "AI计划", _plan_headers(), [_plan_row(item) for item in context.get("plans", [])])
    _write_sheet(wb, "数据边界", ["说明"], [[context.get("data_scope", DATA_SCOPE)]])

    output = BytesIO()
    wb.save(output)
    return output.getvalue()


def report_filename(prefix="yaoniu-review-report", ext="xlsx", generated_at=None):
    generated_at = generated_at or datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_ext = str(ext).lstrip(".") or "xlsx"
    return prefix + "-" + generated_at + "." + safe_ext


def _normalize_holding(row):
    return {
        "code": str(row.get("code", "")),
        "name": str(row.get("name", "")),
        "amount": _to_float(row.get("amount")),
        "cost": _to_float(row.get("cost")),
        "profit": _to_float(row.get("profit")),
        "profit_pct": _to_float(row.get("profit_pct")),
        "daily_profit": _to_float(row.get("daily_profit")),
        "daily_profit_pct": _to_float(row.get("daily_profit_pct")),
        "nav_date": str(row.get("nav_date", "")),
    }


def _normalize_plan(plan):
    triggers = plan.get("triggers", []) or []
    records = plan.get("handled_records", []) or []
    latest_record = records[-1] if records else {}
    return {
        "fund_code": str(plan.get("fund_code", "")),
        "fund_name": str(plan.get("fund_name", "")),
        "plan_type": str(plan.get("plan_type", "")),
        "decision_label": str(plan.get("decision_label", "")),
        "summary": str(plan.get("summary", "")),
        "status": str(plan.get("status", "")),
        "advice_style": str(plan.get("advice_style", "")),
        "triggers": "；".join(_describe_trigger(t) for t in triggers if t.get("enabled", True)),
        "created_at": str(plan.get("created_at", "")),
        "last_triggered_at": str(plan.get("last_triggered_at", "")),
        "snoozed_until": str(plan.get("snoozed_until", "")),
        "last_handled_at": str(plan.get("last_handled_at", "")),
        "last_handled_action": _action_label(plan.get("last_handled_action", "")),
        "last_handled_note": str(plan.get("last_handled_note", "")),
        "handled_count": len(records),
        "latest_snapshot": _snapshot_text(latest_record.get("snapshot", {})),
    }


def _summary_cards(portfolio, review_summary):
    cards = [
        ("总市值", _fmt_money(portfolio.get("total_value", 0))),
        ("总收益", _fmt_money(portfolio.get("total_profit", 0)) + " (" + _fmt_pct(portfolio.get("total_profit_pct", 0)) + ")"),
        ("已触发复盘", str(review_summary.get("triggered", 0))),
        ("活跃计划", str(review_summary.get("active", 0))),
    ]
    html = "<div class='grid'>"
    for label, value in cards:
        html += "<div class='card'><div class='label'>" + _html(label) + "</div><div class='value'>" + _html(value) + "</div></div>"
    return html + "</div>"


def _section_table(title, headers, rows):
    html = "<h2>" + _html(title) + "</h2>"
    if not rows:
        return html + "<p class='muted'>暂无数据。</p>"
    html += "<table><thead><tr>" + "".join("<th>" + _html(h) + "</th>" for h in headers) + "</tr></thead><tbody>"
    for row in rows:
        html += "<tr>" + "".join("<td>" + _html(value) + "</td>" for value in row) + "</tr>"
    return html + "</tbody></table>"


def _review_headers():
    return ["基金", "计划", "状态", "处理状态", "当前值", "复盘线", "上次触发"]


def _review_row(item):
    return [
        str(item.get("fund_name", "")) + " (" + str(item.get("fund_code", "")) + ")",
        item.get("plan_type_label", ""),
        item.get("state", ""),
        item.get("handling_state", ""),
        _fmt_pct(item.get("current_value", 0)),
        item.get("next_trigger", ""),
        item.get("last_triggered_at", ""),
    ]


def _holding_headers():
    return ["代码", "名称", "市值", "成本", "收益", "收益率", "日收益", "净值日期"]


def _workflow_headers():
    return ["优先级", "状态", "来源", "基金/对象", "事项", "处理提示", "原因"]


def _workflow_row(item):
    priority_labels = {"high": "高", "medium": "中", "low": "低"}
    status = "已处理" if item.get("status") == "done" else "待处理"
    target = item.get("fund_name", "") or item.get("fund_code", "") or "-"
    if item.get("fund_code") and item.get("fund_name"):
        target = item.get("fund_name", "") + " (" + item.get("fund_code", "") + ")"
    return [
        priority_labels.get(item.get("priority"), item.get("priority", "")),
        status,
        item.get("source_label", ""),
        target,
        item.get("title", ""),
        item.get("action", ""),
        item.get("reason", ""),
    ]


def _holding_row(item):
    return [
        item.get("code", ""),
        item.get("name", ""),
        _fmt_money(item.get("amount", 0)),
        _fmt_money(item.get("cost", 0)),
        _fmt_money(item.get("profit", 0)),
        _fmt_pct(item.get("profit_pct", 0)),
        _fmt_money(item.get("daily_profit", 0)) + " (" + _fmt_pct(item.get("daily_profit_pct", 0)) + ")",
        item.get("nav_date", ""),
    ]


def _plan_headers():
    return ["基金", "类型", "结论", "状态", "风格", "复盘条件", "处理动作", "处理时间", "延后至", "处理备注", "处理快照", "创建时间", "上次触发"]


def _plan_row(item):
    return [
        item.get("fund_name", "") + " (" + item.get("fund_code", "") + ")",
        item.get("plan_type", ""),
        item.get("decision_label", ""),
        item.get("status", ""),
        item.get("advice_style", ""),
        item.get("triggers", ""),
        item.get("last_handled_action", ""),
        item.get("last_handled_at", ""),
        item.get("snoozed_until", ""),
        item.get("last_handled_note", ""),
        item.get("latest_snapshot", ""),
        item.get("created_at", ""),
        item.get("last_triggered_at", ""),
    ]


def _write_title(ws, title):
    ws.append([title])
    ws["A1"].font = Font(size=16, bold=True)
    ws["A1"].fill = PatternFill("solid", fgColor="EAF2FF")


def _append_table(ws, headers, rows):
    ws.append(headers)
    header_row = ws.max_row
    for cell in ws[header_row]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="F1F5F9")
    for row in rows:
        ws.append(row)
    _format_sheet(ws)


def _write_sheet(wb, title, headers, rows):
    ws = wb.create_sheet(title)
    _append_table(ws, headers, rows)


def _format_sheet(ws):
    for row in ws.iter_rows():
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for column_cells in ws.columns:
        letter = get_column_letter(column_cells[0].column)
        max_len = max((len(str(cell.value or "")) for cell in column_cells), default=0)
        ws.column_dimensions[letter].width = min(max(max_len + 2, 10), 42)


def _describe_trigger(trigger):
    metric_labels = {
        "profit_pct_gte": "收益率达到",
        "profit_pct_lte": "收益率低于",
        "profit_drawdown_gte": "盈利回撤达到",
        "position_weight_gte": "组合占比达到",
    }
    metric = trigger.get("metric")
    return metric_labels.get(metric, str(metric)) + " " + _fmt_pct(trigger.get("value"))


def _action_label(action):
    labels = {
        "processed": "已处理",
        "snoozed": "已延后",
        "adjusted_trigger": "已调整复盘线",
    }
    return labels.get(str(action or ""), "")


def _snapshot_text(snapshot):
    snapshot = snapshot or {}
    parts = []
    if "profit_pct" in snapshot:
        parts.append("收益率 " + _fmt_pct(snapshot.get("profit_pct")))
    if "profit_drawdown_pct" in snapshot:
        parts.append("盈利回撤 " + _fmt_pct(snapshot.get("profit_drawdown_pct")))
    if "portfolio_weight_pct" in snapshot:
        parts.append("仓位 " + _fmt_pct(snapshot.get("portfolio_weight_pct")))
    if "amount" in snapshot:
        parts.append("市值 " + _fmt_money(snapshot.get("amount")))
    return "；".join(parts)


def _fmt_money(value):
    return f"{_to_float(value):,.2f}"


def _fmt_pct(value):
    return f"{_to_float(value):.2f}%"


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _html(value):
    return escape(str(value or ""))
