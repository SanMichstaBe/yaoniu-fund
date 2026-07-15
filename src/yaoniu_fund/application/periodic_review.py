"""
Weekly / monthly review workflow.

Aggregates the daily review handling history, portfolio profit change and
recurring (repeatedly handled) items into a single periodic report. Like the
daily workflow it is read-only over handling history; it does not trade.

The profit-change series comes from PortfolioSnapshotManager, which appends a
lightweight daily snapshot from the scheduler. The series is forward-filling:
until enough snapshots accumulate, the profit-change section degrades
gracefully instead of inventing numbers.
"""

from datetime import datetime, timedelta

from yaoniu_fund.infrastructure.storage.json_store import DataFileError, load_json_file, update_json_file

PERIOD_LABELS = {7: "周复盘", 30: "月复盘"}

# An item handled on >= this many distinct days within the window is treated as
# "recurring" — it kept coming back after being processed, so it was never
# really resolved.
RECURRING_MIN_DAYS = 2

SOURCE_LABELS = {
    "decision_plan": "AI计划",
    "notification": "系统提醒",
    "concentration": "仓位",
    "rebalance": "再平衡",
    "dca": "定投",
    "news": "新闻",
}


class PortfolioSnapshotManager:
    def __init__(self, path="portfolio_snapshot_history.json"):
        self.path = path
        self.data = self._load()

    def _load(self):
        data = load_json_file(self.path, {"snapshots": []}, strict=True)
        if not isinstance(data, dict) or not isinstance(data.get("snapshots"), list):
            raise DataFileError(self.path, "组合快照结构无效")
        return data

    def _save(self):
        local = list(self.data.get("snapshots", []))

        def merge(current):
            if not isinstance(current, dict) or not isinstance(current.get("snapshots"), list):
                raise DataFileError(self.path, "组合快照结构无效")
            by_date = {str(item.get("date", "")): item for item in current["snapshots"]}
            for item in local:
                by_date[str(item.get("date", ""))] = item
            snapshots = sorted(by_date.values(), key=lambda item: str(item.get("date", "")))[-400:]
            return {**current, **self.data, "snapshots": snapshots}

        self.data = update_json_file(self.path, {"snapshots": []}, merge, strict=True)

    def record(self, portfolio_value, snapshot_date=None):
        """Append today's portfolio snapshot. One snapshot per day (last wins)."""
        portfolio_value = portfolio_value or {}
        day = str(snapshot_date or _today())
        snapshot = {
            "date": day,
            "recorded_at": _now(),
            "total_value": _to_float(portfolio_value.get("total_value")),
            "total_cost": _to_float(portfolio_value.get("total_cost")),
            "total_profit": _to_float(portfolio_value.get("total_profit")),
            "total_profit_pct": _to_float(portfolio_value.get("total_profit_pct")),
            "holdings_count": len(portfolio_value.get("holdings", []) or []),
            "holdings": [
                {
                    "code": str(holding.get("code", "")),
                    "name": str(holding.get("name", "")),
                    "value": _to_float(holding.get("amount")),
                    "profit": _to_float(holding.get("profit")),
                    "profit_pct": _to_float(holding.get("profit_pct")),
                }
                for holding in portfolio_value.get("holdings", []) or []
            ],
        }
        snapshots = [s for s in self.data.get("snapshots", []) if s.get("date") != day]
        snapshots.append(snapshot)
        snapshots.sort(key=lambda s: str(s.get("date", "")))
        if len(snapshots) > 400:
            snapshots = snapshots[-400:]
        self.data["snapshots"] = snapshots
        self._save()
        return snapshot

    def list_snapshots(self, since=None):
        self.data = self._load()
        snapshots = list(self.data.get("snapshots", []))
        if since:
            snapshots = [s for s in snapshots if str(s.get("date", "")) >= str(since)]
        return snapshots


def build_periodic_review(
    window_days=7, history_records=None, snapshots=None, today=None, portfolio_value=None, decision_records=None
):
    today = str(today or _today())
    start = _shift_days(today, -(window_days - 1))
    period_label = PERIOD_LABELS.get(window_days, str(window_days) + "天复盘")

    records = _records_in_window(history_records, start, today)
    handling = _handling_summary(records)
    recurring = _recurring_items(records)
    profit = _profit_change(snapshots, start, today)

    return {
        "generated_at": _now(),
        "window_days": window_days,
        "period_label": period_label,
        "start_date": start,
        "end_date": today,
        "handling": handling,
        "recurring": recurring,
        "profit_change": profit,
        "current_attribution": build_current_profit_attribution(portfolio_value),
        "period_attribution": build_period_profit_attribution(snapshots, start, today),
        "headline": _headline(period_label, handling, profit, recurring),
        "decision_audit": build_decision_audit(decision_records, snapshots, start, today),
    }


def build_current_profit_attribution(portfolio_value, top=5):
    """Rank current holdings by cumulative P&L into gain / loss sources (point-in-time)."""
    holdings = (portfolio_value or {}).get("holdings", []) or []
    rows = []
    for holding in holdings:
        rows.append(
            {
                "code": str(holding.get("code", "")),
                "name": str(holding.get("name", "")) or str(holding.get("code", "")),
                "profit": round(_to_float(holding.get("profit")), 2),
                "profit_pct": round(_to_float(holding.get("profit_pct")), 2),
            }
        )
    gainers = sorted([r for r in rows if r["profit"] > 0], key=lambda r: r["profit"], reverse=True)[:top]
    losers = sorted([r for r in rows if r["profit"] < 0], key=lambda r: r["profit"])[:top]
    return {
        "available": bool(rows),
        "gainers": gainers,
        "losers": losers,
        "total_profit": round(sum(r["profit"] for r in rows), 2),
    }


def build_period_profit_attribution(snapshots, start, end, top=5):
    """How much each fund's P&L moved over the window (needs per-holding snapshots)."""
    window = [s for s in (snapshots or []) if start <= str(s.get("date", "")) <= end and s.get("holdings")]
    window.sort(key=lambda s: str(s.get("date", "")))
    if len(window) < 2:
        return {
            "available": False,
            "points": len(window),
            "message": "每只基金的盈亏快照数据积累中，至少需要 2 天含持仓明细的快照后才能展示区间盈亏贡献。",
        }
    first_by_code = {h.get("code"): h for h in window[0].get("holdings", []) or []}
    contributors = []
    for holding in window[-1].get("holdings", []) or []:
        code = holding.get("code")
        prev = first_by_code.get(code)
        if prev is None:
            continue  # newly added during the window — no start baseline to attribute
        change = _to_float(holding.get("profit")) - _to_float(prev.get("profit"))
        contributors.append(
            {
                "code": str(code or ""),
                "name": str(holding.get("name", "")) or str(code or ""),
                "profit_change": round(change, 2),
            }
        )
    gainers = sorted(
        [c for c in contributors if c["profit_change"] > 0], key=lambda c: c["profit_change"], reverse=True
    )[:top]
    losers = sorted([c for c in contributors if c["profit_change"] < 0], key=lambda c: c["profit_change"])[:top]
    return {
        "available": True,
        "points": len(window),
        "start_date": window[0].get("date"),
        "end_date": window[-1].get("date"),
        "gainers": gainers,
        "losers": losers,
    }


def build_decision_audit(decision_records, snapshots, start_date, end_date, top=5):
    """Compare decisions executed before the window against fund performance during the window."""
    lookback_start = _shift_days(start_date, -60)
    prior = [
        r
        for r in (decision_records or [])
        if lookback_start <= str(r.get("created_at", ""))[:10] < start_date
        and r.get("user_action") in ("executed", "planned")
    ]
    if not prior:
        return {"available": False, "message": "暂无可校验的历史决策记录（需先执行过决策）。"}

    profit_change_by_code = _fund_profit_change(snapshots, start_date, end_date)

    results = []
    seen = set()
    for record in sorted(prior, key=lambda r: str(r.get("created_at", "")), reverse=True):
        code = str(record.get("fund_code", "")).strip()
        if not code or code in seen:
            continue
        seen.add(code)
        action = str(record.get("advisor_kind", ""))
        profit_change = profit_change_by_code.get(code)
        if profit_change is not None:
            buy_kinds = {"add", "buy_new", "dca"}
            sell_kinds = {"stop_loss", "take_profit", "drawdown"}
            if action in buy_kinds:
                outcome = (
                    "符合预期" if profit_change > 1.0 else ("与预期相反" if profit_change < -2.0 else "持平/不确定")
                )
            elif action in sell_kinds:
                outcome = (
                    "符合预期" if profit_change < -1.0 else ("与预期相反" if profit_change > 2.0 else "持平/不确定")
                )
            else:
                outcome = "持平/不确定"
        else:
            outcome = None
        results.append(
            {
                "code": code,
                "name": str(record.get("fund_name", code)),
                "decision_date": str(record.get("created_at", ""))[:10],
                "action": action,
                "action_label": str(record.get("advisor_kind_label", action)),
                "profit_pct_change": profit_change,
                "outcome": outcome,
            }
        )
        if len(results) >= top:
            break

    return {
        "available": bool(results),
        "records": results,
        "window_start": start_date,
        "window_end": end_date,
    }


def _fund_profit_change(snapshots, start, end):
    """Per-fund profit_pct delta between earliest and latest snapshot within [start, end]."""
    window = sorted(
        [s for s in (snapshots or []) if start <= str(s.get("date", "")) <= end and s.get("holdings")],
        key=lambda s: str(s.get("date", "")),
    )
    if len(window) < 2:
        return {}
    first_by_code = {str(h.get("code", "")): _to_float(h.get("profit_pct")) for h in window[0].get("holdings", [])}
    result = {}
    for h in window[-1].get("holdings", []) or []:
        code = str(h.get("code", ""))
        if code in first_by_code:
            result[code] = round(_to_float(h.get("profit_pct")) - first_by_code[code], 2)
    return result


def _records_in_window(history_records, start, end):
    result = []
    for record in history_records or []:
        day = str(record.get("handled_at", ""))[:10]
        if not day:
            continue
        if start <= day <= end:
            result.append(record)
    return result


def _handling_summary(records):
    done = [r for r in records if r.get("status") == "done"]
    snoozed = [r for r in records if r.get("status") == "snoozed"]
    by_source = {}
    for record in records:
        source = record.get("source", "")
        label = SOURCE_LABELS.get(source, source or "其它")
        by_source[label] = by_source.get(label, 0) + 1
    by_fund = {}
    for record in records:
        code = str(record.get("fund_code", "")).strip()
        if not code:
            continue
        name = str(record.get("fund_name", "")) or code
        key = name + " (" + code + ")"
        by_fund[key] = by_fund.get(key, 0) + 1
    return {
        "total": len(records),
        "done": len(done),
        "snoozed": len(snoozed),
        "by_source": by_source,
        "by_fund": dict(sorted(by_fund.items(), key=lambda kv: kv[1], reverse=True)),
    }


def _recurring_items(records):
    days_by_item = {}
    meta_by_item = {}
    for record in records:
        item_id = record.get("item_id")
        if not item_id:
            continue
        day = str(record.get("handled_at", ""))[:10]
        days_by_item.setdefault(item_id, set()).add(day)
        meta_by_item[item_id] = record
    recurring = []
    for item_id, days in days_by_item.items():
        if len(days) < RECURRING_MIN_DAYS:
            continue
        meta = meta_by_item.get(item_id, {})
        recurring.append(
            {
                "item_id": item_id,
                "title": str(meta.get("title", "")),
                "source": str(meta.get("source", "")),
                "source_label": SOURCE_LABELS.get(meta.get("source", ""), meta.get("source", "")),
                "fund_code": str(meta.get("fund_code", "")),
                "fund_name": str(meta.get("fund_name", "")),
                "times": len(days),
            }
        )
    recurring.sort(key=lambda item: item["times"], reverse=True)
    return recurring


def _profit_change(snapshots, start, end):
    window = [s for s in (snapshots or []) if start <= str(s.get("date", "")) <= end]
    window.sort(key=lambda s: str(s.get("date", "")))
    if len(window) < 2:
        return {
            "available": False,
            "points": len(window),
            "message": "组合收益快照数据积累中，至少需要 2 天快照后才能展示区间收益变化。",
        }
    first, last = window[0], window[-1]
    value_change = _to_float(last.get("total_value")) - _to_float(first.get("total_value"))
    pct_change = _to_float(last.get("total_profit_pct")) - _to_float(first.get("total_profit_pct"))
    return {
        "available": True,
        "points": len(window),
        "start_date": first.get("date"),
        "end_date": last.get("date"),
        "start_value": _to_float(first.get("total_value")),
        "end_value": _to_float(last.get("total_value")),
        "value_change": round(value_change, 2),
        "start_profit_pct": _to_float(first.get("total_profit_pct")),
        "end_profit_pct": _to_float(last.get("total_profit_pct")),
        "profit_pct_change": round(pct_change, 2),
    }


def _headline(period_label, handling, profit, recurring):
    parts = [period_label + "：共处理 " + str(handling["total"]) + " 项"]
    if recurring:
        parts.append("有 " + str(len(recurring)) + " 项反复触发需重点复盘")
    if profit.get("available"):
        change = profit["value_change"]
        trend = "增长" if change >= 0 else "回撤"
        parts.append("区间市值" + trend + " " + _fmt_money(abs(change)))
    return "；".join(parts) + "。"


def _shift_days(day, delta):
    base = datetime.strptime(str(day), "%Y-%m-%d").date()
    return (base + timedelta(days=delta)).strftime("%Y-%m-%d")


def _fmt_money(value):
    return f"{_to_float(value):,.0f} 元"


def _to_float(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
