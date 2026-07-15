"""Pure presentation models and formatters shared by Streamlit pages."""

import html
import math
import re


def esc(value):
    """Escape values before rendering custom HTML blocks."""
    return html.escape(str(value), quote=True)


def portfolio_signed_number(value, decimals=0):
    """Format portfolio profit values without showing awkward negative zero."""
    rounded = round(float(value or 0), decimals)
    if rounded == 0:
        rounded = 0
    sign = "+" if rounded > 0 else ""
    return sign + f"{rounded:,.{decimals}f}"


def portfolio_tone(value, decimals=2):
    """Map profit direction to the project's China-market color classes."""
    rounded = round(float(value or 0), decimals)
    if rounded > 0:
        return "positive"
    if rounded < 0:
        return "negative"
    return "neutral-value"


def ai_decision_status(config):
    """Build the read-only AI availability card model."""
    config = config if isinstance(config, dict) else {}
    provider_options = {
        "local": "未接入",
        "custom": "自定义 (OpenAI 兼容)",
        "openai": "OpenAI",
        "deepseek": "DeepSeek",
        "mimo": "MiMo",
    }
    provider = str(config.get("provider") or "local")
    enabled = bool(config.get("remote_enabled")) and provider != "local"
    model_field = {
        "openai": "openai_model",
        "deepseek": "deepseek_model",
        "mimo": "mimo_model",
        "custom": "custom_model",
    }.get(provider, "")
    model = str(config.get(model_field) or "").strip() if model_field else ""
    if enabled:
        return {
            "enabled": True,
            "label": provider_options.get(provider, provider),
            "model": model,
            "summary": provider_options.get(provider, provider) + " 已作为 AI 决策大脑启用。",
            "next_step": "本地只提供事实包；买入/加仓/卖出结论全部由 AI 生成。",
        }
    return {
        "enabled": False,
        "label": "AI 未启用",
        "model": "",
        "summary": "远程 AI 未启用，系统只展示事实，不生成买入、加仓、卖出或定投建议。",
        "next_step": "到「设置 / AI 设置」启用远程 AI 后，再查看今日决策。",
    }


def format_history_percent(value):
    """Format a stored decimal return while rejecting non-finite display values."""
    if value is None:
        return "N/A"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return "N/A"
    return f"{number:.2%}"


def build_decision_history_rows(records):
    """Build safe table rows from persisted AI-decision handling records."""
    rows = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        confidence = record.get("confidence")
        confidence = confidence if isinstance(confidence, dict) else {}
        fund_code = str(record.get("fund_code") or "")
        fund_name = str(record.get("fund_name") or fund_code)
        headline = str(record.get("advisor_headline") or record.get("headline") or "")
        kind_label = str(record.get("advisor_kind_label") or "")
        rows.append({
            "处理时间": str(record.get("created_at") or "")[:16].replace("T", " "),
            "基金": fund_name + (("（" + fund_code + "）") if fund_code else ""),
            "AI结论": kind_label + " · " + headline,
            "用户动作": str(record.get("user_action_label") or ""),
            "实际金额": _format_history_amount(record.get("executed_amount")),
            "可信度": str(confidence.get("label") or ""),
            "备注": str(record.get("user_note") or ""),
        })
    return rows


def _format_history_amount(amount):
    if amount in (None, ""):
        return ""
    try:
        number = float(amount)
    except (TypeError, ValueError):
        return ""
    return f"{number:,.0f}" if math.isfinite(number) else ""


def _resolve_executed_amount(user_action, entered_amount):
    if str(user_action or "").strip() != "executed":
        return 0.0
    return advisor_float(entered_amount)


def _confidence_badge_text(action):
    action = action if isinstance(action, dict) else {}
    confidence = action.get("confidence")
    confidence = confidence if isinstance(confidence, dict) else {}
    label = str(confidence.get("label") or "低可信")
    raw_reasons = confidence.get("reasons")
    if isinstance(raw_reasons, set):
        reason_items = sorted(raw_reasons, key=str)
        reasons = "；".join(str(reason).strip() for reason in reason_items if str(reason).strip())
    elif isinstance(raw_reasons, (list, tuple)):
        reasons = "；".join(str(reason).strip() for reason in raw_reasons if str(reason).strip())
    else:
        reasons = str(raw_reasons or "").strip()
    return label + (("：" + reasons) if reasons else "")


def advisor_float(value, default=0.0):
    try:
        fallback = float(default)
    except (TypeError, ValueError):
        fallback = 0.0
    if not math.isfinite(fallback):
        fallback = 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return number if math.isfinite(number) else fallback


def advisor_money(value):
    return f"{advisor_float(value):,.0f} 元"


def advisor_percent(value):
    return f"{advisor_float(value):.1f}%"


def source_state(data):
    if not isinstance(data, dict) or not data:
        return "未取到", "本次未返回可用数据"
    if data.get("available") is False:
        return "降级", str(data.get("message") or data.get("headline") or "数据源暂不可用")
    if data.get("fallback_reason"):
        return "降级", str(data.get("fallback_reason"))
    return "可用", str(data.get("headline") or data.get("summary") or data.get("level") or "已纳入今日事实包")


_advisor_float = advisor_float
_advisor_money = advisor_money
_advisor_percent = advisor_percent
_source_state = source_state


def parse_upgrade_notes(markdown_text, limit=3):
    """Parse recent version sections without including archived numbering."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 3
    if limit <= 0:
        return []

    text = str(markdown_text or "")
    text = re.split(r"\n\s*##\s+历史旧编号归档", text, maxsplit=1)[0]
    matches = list(re.finditer(r"^\s*##\s+(v[^\n]+)", text, flags=re.MULTILINE))
    notes = []
    for index, match in enumerate(matches):
        title = match.group(1).strip()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[start:end]
        theme_match = re.search(r"###\s+升级主题\s+(.+?)(?=\n###|\Z)", body, flags=re.S)
        theme = "版本更新"
        if theme_match:
            theme_lines = [line.strip() for line in theme_match.group(1).splitlines() if line.strip()]
            if theme_lines:
                theme = theme_lines[0]
        bullets = []
        for line in body.splitlines():
            bullet_match = re.match(r"(?:[-*]|\d+[.)])\s+(.+)", line.strip())
            if bullet_match:
                bullets.append(bullet_match.group(1).strip())
            if len(bullets) >= 4:
                break
        notes.append({"title": title, "theme": theme, "bullets": bullets})
        if len(notes) >= limit:
            break
    return notes


def normalize_alerts_for_display(alerts):
    """Merge conflicting market alerts and remove legacy local trade advice."""
    alert_rows = [dict(alert) for alert in (alerts or []) if isinstance(alert, dict)]
    zone_keys = ("低位区域", "高位区域", "偏低区间", "偏高区间")
    today_market = [
        alert
        for alert in alert_rows
        if str(alert.get("fund_code", "")) == "MARKET" and not alert.get("read", False)
    ]
    has_low = any(
        any(key in str(alert.get("message", "")) for key in ("低位区域", "偏低区间"))
        for alert in today_market
    )
    has_high = any(
        any(key in str(alert.get("message", "")) for key in ("高位区域", "偏高区间"))
        for alert in today_market
    )

    normalized = []
    inserted = False
    for alert in alert_rows:
        message = str(alert.get("message", ""))
        is_conflicting_market = (
            has_low
            and has_high
            and str(alert.get("fund_code", "")) == "MARKET"
            and not alert.get("read", False)
            and any(key in message for key in zone_keys)
        )
        if is_conflicting_market:
            if not inserted:
                merged = dict(alert)
                merged["type"] = "市场分歧提醒"
                merged["message"] = (
                    "市场信号分歧（事实）：情绪与价格分位读数不一致。"
                    "买卖结论请到操作台由远程 AI 判断。"
                )
                merged["priority"] = "high"
                normalized.append(merged)
                inserted = True
            continue

        cleaned = dict(alert)
        cleaned["message"] = _sanitize_alert_message(message)
        details = cleaned.get("details")
        if isinstance(details, dict) and details.get("recommendation"):
            details = dict(details)
            recommendation = str(details.get("recommendation") or "")
            banned = ("可以关注", "暂不建议", "优质买点", "较好买点", "强烈", "推荐买入")
            if any(label in recommendation for label in banned):
                details["recommendation"] = "回调特征（事实）"
            cleaned["details"] = details
        normalized.append(cleaned)
    return normalized


def signal_meta(signal):
    """Return a localized signal label and a safe CSS state class."""
    labels = {
        "bullish": ("偏强", "state-bullish"),
        "bearish": ("偏弱", "state-bearish"),
        "neutral": ("中性", "state-neutral"),
    }
    return labels.get(signal, (signal, "state-neutral"))


def _sanitize_alert_message(message):
    text = str(message or "")
    if not text:
        return text
    replacements = (
        ("可关注分批配置", "区间事实；是否配置由远程 AI 判断"),
        ("注意追高风险", "区间事实；是否控仓由远程 AI 判断"),
        ("不要简单抄底或追高，等待AI结合候选质量判断", "买卖结论请到操作台由远程 AI 判断"),
        ("不要简单抄底或追高，等待 AI 综合候选质量、仓位和买点后再行动", "买卖结论请到操作台由远程 AI 判断"),
        ("适合加入观察并分批观察，不建议一次性重仓。", "是否买入由远程 AI 判断，本条不是操作结论。"),
        ("不建议一次性重仓。", "是否买入由远程 AI 判断。"),
        ("系统建议“可以关注”", "深度标签「浅回调特征」"),
        ("系统建议“暂不建议”", "深度标签「回调特征不足」"),
        ("系统建议“优质买点”", "深度标签「深回调且趋势企稳」"),
        ("系统建议“较好买点”", "深度标签「中深回调特征」"),
        ("系统建议“", "深度标签「"),
        ("”，适合加入观察并分批观察", "」"),
        ("发现未关注回撤机会：", "回撤事实候选："),
    )
    for old, new in replacements:
        text = text.replace(old, new)
    return re.sub(r"系统建议[“\"「]([^”\"」]+)[”\"」]", r"深度标签「\1」", text)


__all__ = [
    "ai_decision_status",
    "advisor_float",
    "advisor_money",
    "advisor_percent",
    "build_decision_history_rows",
    "esc",
    "format_history_percent",
    "normalize_alerts_for_display",
    "parse_upgrade_notes",
    "portfolio_signed_number",
    "portfolio_tone",
    "signal_meta",
    "source_state",
]
