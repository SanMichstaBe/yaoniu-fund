"""
AI decision review domain helpers.

The module audits local decision handling records against the latest portfolio
state. It is read-only and intentionally conservative: when outcome evidence is
insufficient, it says "待积累" instead of inventing performance.
"""

from datetime import date, datetime

BUY_KINDS = {"add", "buy_new", "dca", "watch_buy", "trial_buy"}
SELL_KINDS = {"stop_loss", "take_profit", "drawdown", "sell", "reduce"}
REVIEW_ACTIONS = {"executed", "planned", "review_later", "watch"}


def build_decision_review(records, portfolio_value=None, snapshots=None, today=None, max_rows=12):
    records = [_as_dict(item) for item in list(records or []) if isinstance(item, dict)]
    today_date = _parse_date(today) or date.today()
    holdings = _as_dict(portfolio_value).get("holdings", []) or []
    latest_by_code = _latest_holding_by_code(holdings, snapshots)

    rows = []
    due_reviews = 0
    evaluated = 0
    positive = 0
    negative = 0
    by_action = {}
    by_confidence = {}

    for record in sorted(records, key=lambda item: str(item.get("created_at", "")), reverse=True):
        action_key = str(record.get("user_action", ""))
        by_action[action_key] = by_action.get(action_key, 0) + 1
        confidence_label = (_as_dict(record.get("confidence")).get("label") or "未标注")
        by_confidence[confidence_label] = by_confidence.get(confidence_label, 0) + 1

        created = _parse_date(record.get("created_at"))
        age_days = (today_date - created).days if created else None
        if action_key == "review_later" and age_days is not None and age_days >= 7:
            due_reviews += 1

        row = _build_review_row(record, latest_by_code, age_days)
        if row["outcome_level"] == "positive":
            evaluated += 1
            positive += 1
        elif row["outcome_level"] == "negative":
            evaluated += 1
            negative += 1
        elif row["outcome_level"] == "neutral":
            evaluated += 1
        rows.append(row)

    rows = rows[:max_rows]
    total = len(records)
    handled = sum(count for action, count in by_action.items() if action in REVIEW_ACTIONS)
    headline = _headline(total, handled, due_reviews, evaluated, positive, negative)
    return {
        "summary": {
            "total_records": total,
            "handled_records": handled,
            "due_reviews": due_reviews,
            "evaluated_records": evaluated,
            "positive_outcomes": positive,
            "negative_outcomes": negative,
            "headline": headline,
        },
        "rows": rows,
        "by_action": by_action,
        "by_confidence": by_confidence,
        "data_scope": "基于本地 AI 决策处理记录、处理时快照和当前/最近组合快照做复盘，不自动交易。",
    }


def _build_review_row(record, latest_by_code, age_days):
    code = str(record.get("fund_code", "")).strip()
    latest = latest_by_code.get(code, {})
    snapshot = _as_dict(record.get("snapshot"))
    start_profit_pct = _to_float(snapshot.get("profit_pct"), None)
    latest_profit_pct = _to_float(latest.get("profit_pct"), None)
    change = None
    if start_profit_pct is not None and latest_profit_pct is not None:
        change = round(latest_profit_pct - start_profit_pct, 2)

    outcome_level, outcome_label = _outcome(record, latest, change)
    if str(record.get("user_action", "")) == "review_later" and age_days is not None and age_days >= 7:
        review_state = "到期复盘"
    elif str(record.get("user_action", "")) == "review_later":
        review_state = "等待复盘"
    else:
        review_state = "已处理"

    return {
        "日期": str(record.get("created_at", ""))[:10],
        "基金": (record.get("fund_name") or code) + (("（" + code + "）") if code else ""),
        "AI建议": str(record.get("advisor_kind_label", "") or record.get("advisor_kind", "")),
        "用户处理": str(record.get("user_action_label", "") or record.get("user_action", "")),
        "处理金额": _money(record.get("executed_amount")),
        "复盘状态": review_state,
        "处理后收益变化": "待积累" if change is None else _signed(change) + "%",
        "结论": outcome_label,
        "outcome_level": outcome_level,
        "备注": str(record.get("user_note", "")),
    }


def _outcome(record, latest, profit_pct_change):
    if not latest:
        return "unknown", "当前组合未找到该基金"
    if profit_pct_change is None:
        return "unknown", "缺少可比收益快照"
    kind = str(record.get("advisor_kind", ""))
    if kind in BUY_KINDS:
        if profit_pct_change > 1:
            return "positive", "买入/加仓后表现正向"
        if profit_pct_change < -2:
            return "negative", "买入/加仓后表现承压"
        return "neutral", "表现接近持平"
    if kind in SELL_KINDS:
        if profit_pct_change < -1:
            return "positive", "卖出/减仓风险提示有效"
        if profit_pct_change > 2:
            return "negative", "卖出后标的继续走强"
        return "neutral", "卖出后变化不明显"
    return "neutral", "观察项，继续积累样本"


def _latest_holding_by_code(holdings, snapshots):
    result = {}
    for holding in holdings or []:
        holding = _as_dict(holding)
        code = str(holding.get("code", "")).strip()
        if code:
            result[code] = {
                "name": holding.get("name", ""),
                "value": _to_float(holding.get("amount")),
                "profit_pct": _to_float(holding.get("profit_pct"), None),
            }
    if result:
        return result
    ordered = sorted((_as_dict(item) for item in snapshots or []), key=lambda item: str(item.get("date", "")))
    for holding in (_as_dict(ordered[-1]).get("holdings", []) if ordered else []):
        holding = _as_dict(holding)
        code = str(holding.get("code", "")).strip()
        if code:
            result[code] = {
                "name": holding.get("name", ""),
                "value": _to_float(holding.get("value")),
                "profit_pct": _to_float(holding.get("profit_pct"), None),
            }
    return result


def _headline(total, handled, due_reviews, evaluated, positive, negative):
    if total <= 0:
        return "暂无 AI 决策处理记录，先从今日决策单保存处理动作后再复盘。"
    parts = ["已有 " + str(total) + " 条处理记录"]
    if handled:
        parts.append(str(handled) + " 条进入闭环")
    if due_reviews:
        parts.append(str(due_reviews) + " 条 7 天复盘到期")
    if evaluated:
        parts.append(str(positive) + " 条正向、" + str(negative) + " 条承压")
    return "，".join(parts) + "。"


def _parse_date(value):
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _money(value):
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0
    return "" if abs(amount) < 0.01 else f"{amount:,.0f}"


def _signed(value):
    return ("+" if value > 0 else "") + f"{value:.2f}"
