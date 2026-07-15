"""
Market main-capital fund-flow provider — a review factor, not a prediction.

Answers "when the market moved, was main capital flowing in or out, and which
way did the super-large orders go". Opt-in and heavily cached, because the
upstream source (Eastmoney via akshare) intermittently rate-limits residential
IPs; on failure it falls back to cache and degrades gracefully. It never
predicts next-day moves and never trades.
"""

from datetime import datetime, timedelta

from yaoniu_fund.infrastructure.runtime.timeout import run_daemon_timeout
from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

DATA_SCOPE = (
    "大盘主力资金流来自东财公开数据，用作复盘资金面参考，"
    "说明当日主力资金进出方向，不预测次日涨跌，也不自动交易。"
)

# akshare stock_market_fund_flow column names.
COL_DATE = "日期"
COL_MAIN_NET = "主力净流入-净额"
COL_MAIN_PCT = "主力净流入-净占比"
COL_SUPER_NET = "超大单净流入-净额"


class AkshareMarketFundFlowFetcher:
    def fetch(self):
        import akshare as ak

        return ak.stock_market_fund_flow()


def get_market_fund_flow(fetcher=None, cache_path="fund_flow_cache.json", cache_hours=6, timeout_seconds=10):
    cached = _load_cache(cache_path, cache_hours)
    if cached:
        cached["from_cache"] = True
        return cached

    fetcher = fetcher or AkshareMarketFundFlowFetcher()
    df, error = _call_with_timeout(fetcher.fetch, timeout_seconds)
    if df is None:
        # Fall back to any not-too-old cache before giving up.
        stale = _load_cache(cache_path, cache_hours=24 * 7)
        if stale:
            stale["from_cache"] = True
            stale["stale"] = True
            return stale
        return {
            "available": False,
            "message": "大盘资金流数据暂不可用（数据源限流或网络问题），稍后重试。",
            "error": str(error or ""),
            "data_scope": DATA_SCOPE,
            "from_cache": False,
            "updated_at": _now(),
        }

    summary = build_fund_flow_summary(df)
    summary["data_scope"] = DATA_SCOPE
    summary["updated_at"] = _now()
    summary["from_cache"] = False
    if summary.get("available"):
        _save_cache(cache_path, summary)
    return summary


def build_fund_flow_summary(df, recent_days=10):
    rows = _normalize_rows(df)
    if not rows:
        return {"available": False, "message": "大盘资金流数据为空。"}
    rows = rows[-recent_days:]
    latest = rows[-1]
    streak_days, streak_direction = _streak(rows)
    return {
        "available": True,
        "latest_date": latest["date"],
        "main_net": latest["main_net"],
        "main_pct": latest["main_pct"],
        "super_net": latest["super_net"],
        "streak_days": streak_days,
        "streak_direction": streak_direction,
        "recent": rows,
        "headline": _headline(latest, streak_days, streak_direction),
    }


def _normalize_rows(df):
    if df is None or not hasattr(df, "to_dict"):
        return []
    try:
        records = df.tail(20).to_dict("records")
    except Exception:
        return []
    rows = []
    for record in records:
        date = str(record.get(COL_DATE, "")).strip()
        if not date:
            continue
        rows.append({
            "date": date,
            "main_net": _to_float(record.get(COL_MAIN_NET)),
            "main_pct": _to_float(record.get(COL_MAIN_PCT)),
            "super_net": _to_float(record.get(COL_SUPER_NET)),
        })
    return rows


def _streak(rows):
    """Consecutive trailing days with the same main-net-flow sign."""
    if not rows:
        return 0, ""
    last_sign = 1 if rows[-1]["main_net"] >= 0 else -1
    days = 0
    for row in reversed(rows):
        sign = 1 if row["main_net"] >= 0 else -1
        if sign != last_sign:
            break
        days += 1
    return days, ("流入" if last_sign > 0 else "流出")


def _headline(latest, streak_days, streak_direction):
    direction = "净流入" if latest["main_net"] >= 0 else "净流出"
    text = (
        "今日大盘主力" + direction + " " + _yi(latest["main_net"])
        + "（净占比 " + f"{latest['main_pct']:+.2f}%" + "），"
        + "超大单" + ("净流入 " if latest["super_net"] >= 0 else "净流出 ") + _yi(latest["super_net"]) + "。"
    )
    if streak_days >= 2:
        text += "已连续 " + str(streak_days) + " 日主力净" + streak_direction + "。"
    return text


def _yi(value):
    """Format a CNY amount (yuan) as 亿元."""
    return f"{_to_float(value) / 1e8:,.1f} 亿元"


def _load_cache(path, cache_hours):
    cache = load_json_file(path, {})
    if not isinstance(cache, dict):
        return None
    cached_at = _parse_dt(cache.get("cached_at"))
    if not cached_at or datetime.now() - cached_at > timedelta(hours=cache_hours):
        return None
    result = cache.get("result")
    return dict(result) if isinstance(result, dict) else None


def _save_cache(path, result):
    save_json_file(path, {"cached_at": _now(), "result": result})


def _call_with_timeout(fn, timeout_seconds):
    result, error = run_daemon_timeout(fn, timeout_seconds)
    if error is None:
        return result, None
    if error == "请求超时":
        return None, error
    return None, str(error)[:120]


def _parse_dt(value):
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ===== v3.12 个股资金流（重仓股）=====

INDIV_COL_DATE = "日期"
INDIV_COL_MAIN = "主力净流入-净额"
INDIV_COL_MAIN_PCT = "主力净流入-净占比"
INDIV_COL_SUPER = "超大单净流入-净额"


class AkshareIndividualFundFlowFetcher:
    def fetch(self, stock, market):
        import akshare as ak

        return ak.stock_individual_fund_flow(stock=str(stock), market=str(market))


def get_individual_fund_flow(stock, market="sh", fetcher=None, cache_path=None, cache_hours=6, timeout_seconds=10):
    stock = str(stock or "").strip()
    if not stock:
        return {"available": False, "message": "缺少股票代码。"}
    cache_path = cache_path or ("fund_flow_indiv_%s.json" % stock)
    cached = _load_cache(cache_path, cache_hours)
    if cached:
        cached["from_cache"] = True
        return cached

    fetcher = fetcher or AkshareIndividualFundFlowFetcher()
    df, error = _call_with_timeout(lambda: fetcher.fetch(stock, market), timeout_seconds)
    if df is None:
        stale = _load_cache(cache_path, cache_hours=24 * 7)
        if stale:
            stale["from_cache"] = True
            stale["stale"] = True
            return stale
        return {"available": False, "stock": stock,
                "message": "个股资金流数据暂不可用（数据源限流或网络问题）。",
                "error": str(error or ""), "from_cache": False, "updated_at": _now()}

    summary = build_individual_flow_summary(df, stock)
    summary["from_cache"] = False
    summary["updated_at"] = _now()
    if summary.get("available"):
        _save_cache(cache_path, summary)
    return summary


def build_individual_flow_summary(df, stock="", recent_days=5):
    rows = _normalize_indiv_rows(df)
    if not rows:
        return {"available": False, "stock": stock, "message": "个股资金流数据为空。"}
    rows = rows[-recent_days:]
    latest = rows[-1]
    streak_days, streak_direction = _streak(rows)
    direction = "净流入" if latest["main_net"] >= 0 else "净流出"
    headline = (
        "个股主力" + direction + " " + _yi(latest["main_net"])
        + "（净占比 " + f"{latest['main_pct']:+.2f}%" + "）"
        + ("，连续 " + str(streak_days) + " 日净" + streak_direction if streak_days >= 2 else "") + "。"
    )
    return {"available": True, "stock": stock, "latest_date": latest["date"],
            "main_net": latest["main_net"], "main_pct": latest["main_pct"],
            "super_net": latest["super_net"], "streak_days": streak_days,
            "streak_direction": streak_direction, "headline": headline}


def _normalize_indiv_rows(df):
    if df is None or not hasattr(df, "to_dict"):
        return []
    try:
        records = df.tail(10).to_dict("records")
    except Exception:
        return []
    rows = []
    for record in records:
        date = str(record.get(INDIV_COL_DATE, "")).strip()
        if not date:
            continue
        rows.append({
            "date": date,
            "main_net": _to_float(record.get(INDIV_COL_MAIN)),
            "main_pct": _to_float(record.get(INDIV_COL_MAIN_PCT)),
            "super_net": _to_float(record.get(INDIV_COL_SUPER)),
        })
    return rows
