"""
Sell / take-profit discipline domain rules.

Checks every holding against user-set profit-based discipline lines — take
profit, stop loss and profit drawdown from peak — so selling decisions follow
rules instead of emotion. Profit drawdown uses the per-holding profit series
from the daily snapshots (forward-accumulating), so it degrades to no drawdown
signal until enough history exists. Review-only; it never trades.
"""

from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

DEFAULT_TAKE_PROFIT_PCT = 30.0
DEFAULT_STOP_LOSS_PCT = -15.0
DEFAULT_DRAWDOWN_PP = 10.0

SIGNAL_LABELS = {
    "take_profit": "止盈线",
    "stop_loss": "止损线",
    "drawdown": "盈利回撤",
}


class SellDisciplineConfig:
    def __init__(self, path="sell_discipline.json"):
        self.path = path
        self.data = self._load()

    def _load(self):
        data = load_json_file(self.path, {})
        return data if isinstance(data, dict) else {}

    def _save(self):
        save_json_file(self.path, self.data)

    def take_profit_pct(self):
        return _to_float(self.data.get("take_profit_pct"), DEFAULT_TAKE_PROFIT_PCT)

    def stop_loss_pct(self):
        return _to_float(self.data.get("stop_loss_pct"), DEFAULT_STOP_LOSS_PCT)

    def drawdown_pp(self):
        return _to_float(self.data.get("drawdown_pp"), DEFAULT_DRAWDOWN_PP)

    def save_config(self, *, take_profit_pct=None, stop_loss_pct=None, drawdown_pp=None):
        if take_profit_pct is not None:
            self.data["take_profit_pct"] = _to_float(take_profit_pct, DEFAULT_TAKE_PROFIT_PCT)
        if stop_loss_pct is not None:
            self.data["stop_loss_pct"] = _to_float(stop_loss_pct, DEFAULT_STOP_LOSS_PCT)
        if drawdown_pp is not None:
            self.data["drawdown_pp"] = _to_float(drawdown_pp, DEFAULT_DRAWDOWN_PP)
        self._save()
        return self.data


def build_sell_discipline(holdings, snapshots=None, config=None):
    """Return holdings that trip a sell-discipline line, with their signals."""
    config = config or SellDisciplineConfig()
    take_profit = config.take_profit_pct()
    stop_loss = config.stop_loss_pct()
    drawdown_line = config.drawdown_pp()
    peak_by_code = _peak_profit_by_code(snapshots)

    results = []
    for holding in holdings or []:
        code = str(holding.get("code", ""))
        profit_pct = _to_float(holding.get("profit_pct"))
        has_peak_history = code in peak_by_code
        peak = max(peak_by_code.get(code, profit_pct), profit_pct)
        drawdown = round(max(0.0, peak - profit_pct), 2) if has_peak_history else 0.0

        signals = []
        if profit_pct >= take_profit:
            signals.append({"type": "take_profit", "label": SIGNAL_LABELS["take_profit"],
                            "detail": f"收益 {profit_pct:.1f}% ≥ 止盈线 {take_profit:.0f}%"})
        if profit_pct <= stop_loss:
            signals.append({"type": "stop_loss", "label": SIGNAL_LABELS["stop_loss"],
                            "detail": f"收益 {profit_pct:.1f}% ≤ 止损线 {stop_loss:.0f}%"})
        if has_peak_history and drawdown >= drawdown_line:
            signals.append({"type": "drawdown", "label": SIGNAL_LABELS["drawdown"],
                            "detail": f"自峰值 {peak:.1f}% 回撤 {drawdown:.1f}pp"})
        if not signals:
            continue

        has_loss = any(s["type"] == "stop_loss" for s in signals)
        priority = "high" if has_loss or drawdown >= drawdown_line * 1.5 else "medium"
        results.append({
            "code": code,
            "name": holding.get("name", "") or code,
            "current_profit_pct": round(profit_pct, 2),
            "peak_profit_pct": round(peak, 2),
            "drawdown_pp": drawdown,
            "signals": signals,
            "priority": priority,
            "action": _sell_action(signals),
        })
    results.sort(key=lambda r: (0 if r["priority"] == "high" else 1, -r["drawdown_pp"]))
    return results


def staged_exit_plan(holding_value, batches=3, first_batch_pct=40):
    """A simple staged take-profit plan: trim first_batch_pct now, rest evenly."""
    batches = max(1, min(4, int(batches or 1)))
    holding_value = _to_float(holding_value)
    if holding_value <= 0:
        return []
    if batches == 1:
        return [{"batch": 1, "ratio_pct": 100, "amount": round(holding_value)}]
    first = max(10, min(80, _to_float(first_batch_pct)))
    rest = (100 - first) / (batches - 1)
    plan = []
    for i in range(batches):
        ratio = first if i == 0 else rest
        plan.append({"batch": i + 1, "ratio_pct": round(ratio, 1), "amount": round(holding_value * ratio / 100)})
    return plan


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


def _sell_action(signals):
    """Fact label for which discipline line(s) were hit — not a sell verdict."""
    types = {s["type"] for s in signals}
    labels = []
    if "stop_loss" in types:
        labels.append("触及止损线")
    if "drawdown" in types:
        labels.append("触及盈利回撤线")
    if "take_profit" in types:
        labels.append("触及止盈线")
    if not labels:
        return "已触及纪律线（事实）；是否卖出由远程 AI 判断。"
    return "、".join(labels) + "（事实）；是否卖出由远程 AI 判断。"


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)
