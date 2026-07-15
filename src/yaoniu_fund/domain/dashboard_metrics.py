"""
Personal investment dashboard domain metrics.

Aggregates the data accumulated by the daily snapshots and review history into
long-term metrics: cumulative return, max drawdown, review handling quality,
recurring problems and current risk exposure. Pure local; it summarizes, it
does not trade or predict.
"""

from yaoniu_fund.domain.portfolio_rebalancer import classify_fund


def build_dashboard_metrics(snapshots=None, history_records=None, portfolio_value=None):
    snapshots = list(snapshots or [])
    portfolio_value = portfolio_value or {}

    return {
        "performance": _performance(snapshots, portfolio_value),
        "review_quality": _review_quality(history_records),
        "exposure": _exposure(portfolio_value),
        "snapshot_days": len(snapshots),
    }


def _performance(snapshots, portfolio_value):
    series = [_to_float(s.get("total_value")) for s in snapshots if _to_float(s.get("total_value")) > 0]
    latest_profit_pct = _to_float(portfolio_value.get("total_profit_pct"))
    if not series and portfolio_value.get("total_value"):
        series = [_to_float(portfolio_value.get("total_value"))]
    max_drawdown = _max_drawdown(series)
    return {
        "cumulative_return_pct": round(latest_profit_pct, 2),
        "max_drawdown_pct": round(max_drawdown, 2),
        "points": len(series),
        "available": len(series) >= 2,
    }


def _review_quality(history_records):
    records = history_records or []
    done = [r for r in records if r.get("status") == "done"]
    snoozed = [r for r in records if r.get("status") == "snoozed"]
    handled = len(done) + len(snoozed)
    done_rate = round(len(done) / handled * 100) if handled else 0

    days_by_item = {}
    for record in records:
        item_id = record.get("item_id")
        if not item_id:
            continue
        day = str(record.get("handled_at", ""))[:10]
        days_by_item.setdefault(item_id, set()).add(day)
    recurring = sum(1 for days in days_by_item.values() if len(days) >= 2)

    return {
        "handled": handled,
        "done": len(done),
        "snoozed": len(snoozed),
        "done_rate_pct": done_rate,
        "recurring_items": recurring,
    }


def _exposure(portfolio_value):
    holdings = portfolio_value.get("holdings", []) or []
    total = _to_float(portfolio_value.get("total_value"))
    by_category = {}
    for holding in holdings:
        category = classify_fund(holding.get("name", ""))
        by_category[category] = by_category.get(category, 0.0) + _to_float(holding.get("amount"))
    rows = []
    for category, amount in by_category.items():
        rows.append({"category": category, "weight": round(amount / total * 100, 1) if total > 0 else 0})
    rows.sort(key=lambda r: r["weight"], reverse=True)
    top = rows[0] if rows else None
    return {
        "categories": rows,
        "holdings_count": len(holdings),
        "top_category": top,
    }


def _max_drawdown(series):
    if len(series) < 2:
        return 0.0
    peak = series[0]
    max_dd = 0.0
    for value in series:
        if value > peak:
            peak = value
        if peak > 0:
            dd = (peak - value) / peak * 100
            if dd > max_dd:
                max_dd = dd
    return max_dd


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)
