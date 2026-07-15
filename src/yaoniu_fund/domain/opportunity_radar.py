"""
Buy / add-position opportunity radar.

Scans current holdings for add-position candidates: a fund that has pulled back
(drawdown from its peak profit or sitting at a loss) AND still has room under
its risk-budget single-fund cap. Pure local calculation over holdings, the
per-holding profit snapshots (peak) and the risk budget; it never trades and
makes no return promises.
"""

from yaoniu_fund.domain.risk_budget import RiskBudgetManager

DEFAULT_DRAWDOWN_MIN = 8.0   # min drawdown (pp) from peak to count as pulled back
DEFAULT_ROOM_MIN = 1.0       # min weight room (pp) under the cap to add


def build_opportunity_radar(holdings, snapshots=None, manager=None, total_value=None,
                            drawdown_min=DEFAULT_DRAWDOWN_MIN):
    manager = manager or RiskBudgetManager()
    single_cap = manager.single_fund_cap()
    fund_caps = manager.fund_caps()
    holdings = holdings or []
    if total_value is None:
        total_value = sum(_to_float(h.get("amount")) for h in holdings)
    total_value = _to_float(total_value)
    if total_value <= 0:
        return []

    peak_by_code = _peak_profit_by_code(snapshots)
    trend_by_code = _profit_trend_by_code(snapshots)
    candidates = []
    for holding in holdings:
        code = str(holding.get("code", ""))
        weight = _to_float(holding.get("amount")) / total_value * 100
        profit_pct = _to_float(holding.get("profit_pct"))
        cap = _to_float(fund_caps.get(code), single_cap) if fund_caps.get(code) else single_cap
        room = round(cap - weight, 1)
        if room < DEFAULT_ROOM_MIN:
            continue  # already near/over its cap, no room to add

        has_peak_history = code in peak_by_code
        peak = max(peak_by_code.get(code, profit_pct), profit_pct)
        drawdown = round(max(0.0, peak - profit_pct), 2) if has_peak_history else 0.0

        signals = []
        if drawdown >= drawdown_min:
            signals.append(f"较峰值回撤 {drawdown:.1f}pp")
        if profit_pct < 0:
            signals.append(f"当前浮亏 {profit_pct:.1f}%")
        if not signals:
            continue

        # Trend is a ledger fact only (recent profit path), not a trade score.
        trend = trend_by_code.get(code)
        still_falling = trend == "falling"
        if still_falling:
            signals.append("近期收益仍在下行，尚未企稳")
        note = (
            "事实：较峰值有回撤且近期收益仍在下行；仓位未顶满。是否补仓由 AI 判断。"
            if still_falling else
            "事实：较峰值有回撤/浮亏，且单只仓位未顶满。是否补仓由 AI 判断。"
        )

        candidates.append({
            "code": code,
            "name": holding.get("name", "") or code,
            "weight": round(weight, 1),
            "profit_pct": round(profit_pct, 2),
            "peak_profit_pct": round(peak, 2),
            "drawdown_pp": drawdown,
            "room_pp": room,
            "trend": trend or "unknown",
            "signals": signals,
            "note": note,
            # Backward-compat keys for older UI; not a ranking algorithm.
            "action": note,
            "score": round(drawdown, 1),
        })
    # Sort by raw drawdown then room — pure arithmetic, not a composite score.
    candidates.sort(key=lambda c: (c["drawdown_pp"], c["room_pp"]), reverse=True)
    return candidates


def _peak_profit_by_code(snapshots):
    peak = {}
    for snapshot in snapshots or []:
        for holding in snapshot.get("holdings", []) or []:
            code = str(holding.get("code", ""))
            if not code:
                continue
            value = _to_float(holding.get("profit_pct"))
            if code not in peak or value > peak[code]:
                peak[code] = value
    return peak


def _profit_trend_by_code(snapshots):
    """按基金从近到远的收益序列判断趋势：rising/flat/falling/unknown。

    snapshots 按时间正序（旧→新）存放，取每只基金最近的收益序列，
    若最近 3 个点持续下行则判 falling，持续上行判 rising，其余 flat。
    数据不足判 unknown。
    """
    series = {}
    for snapshot in snapshots or []:
        for holding in snapshot.get("holdings", []) or []:
            code = str(holding.get("code", ""))
            if not code:
                continue
            series.setdefault(code, []).append(_to_float(holding.get("profit_pct")))
    trend = {}
    for code, values in series.items():
        if len(values) < 3:
            trend[code] = "unknown"
            continue
        recent = values[-3:]
        if recent[0] > recent[1] > recent[2]:
            trend[code] = "falling"
        elif recent[0] < recent[1] < recent[2]:
            trend[code] = "rising"
        else:
            trend[code] = "flat"
    return trend


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)
