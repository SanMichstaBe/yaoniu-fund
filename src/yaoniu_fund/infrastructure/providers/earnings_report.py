"""
Earnings / results-report provider (业绩快报) with a surprise read.

Pulls a stock's latest results snapshot (revenue and net-profit year-on-year
growth) and classifies it as 超预期 / 符合预期 / 不及预期 by growth thresholds.
Opt-in and cached; on source failure it falls back to cache then degrades.
This is an event read, not an audited estimate-vs-actual comparison, and it
never trades.
"""

from datetime import datetime, timedelta

from yaoniu_fund.infrastructure.runtime.timeout import run_daemon_timeout
from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

# Net-profit yoy thresholds for the surprise read.
BEAT_PROFIT_YOY = 30.0
MISS_PROFIT_YOY = 0.0

REVENUE_YOY_KEYS = ["营业收入-同比增长", "营业总收入同比", "营收同比", "营业收入同比增长"]
PROFIT_YOY_KEYS = ["净利润-同比增长", "净利润同比", "归母净利润同比", "净利润同比增长"]
PERIOD_KEYS = ["报告期", "公告日期", "报告日期"]


class AkshareEarningsFetcher:
    def fetch(self, stock):
        import akshare as ak

        # 业绩快报：返回全市场，本地按代码筛选最近一条
        df = ak.stock_yjkb_em(date=_recent_report_period())
        if df is None or not hasattr(df, "to_dict"):
            return None
        code_col = _find_key(df.columns, ["股票代码", "代码"])
        if not code_col:
            return None
        match = df[df[code_col].astype(str).str.zfill(6) == str(stock).zfill(6)]
        return match.to_dict("records")[0] if len(match) else {}


def get_earnings_report(stock, fetcher=None, cache_path=None, cache_hours=24, timeout_seconds=10):
    stock = str(stock or "").strip()
    if not stock:
        return {"available": False, "message": "缺少股票代码。"}
    cache_path = cache_path or ("earnings_%s.json" % stock)
    cached = _load_cache(cache_path, cache_hours)
    if cached:
        cached["from_cache"] = True
        return cached

    fetcher = fetcher or AkshareEarningsFetcher()
    record, error = _safe(lambda: fetcher.fetch(stock), timeout_seconds)
    if record is None:
        stale = _load_cache(cache_path, cache_hours=24 * 30)
        if stale:
            stale["from_cache"] = True
            stale["stale"] = True
            return stale
        return {"available": False, "stock": stock,
                "message": "财报/业绩快报数据暂不可用（数据源限流或暂无快报）。",
                "error": str(error or ""), "from_cache": False, "updated_at": _now()}

    summary = build_earnings_summary(record, stock)
    summary["from_cache"] = False
    summary["updated_at"] = _now()
    if summary.get("available"):
        _save_cache(cache_path, summary)
    return summary


def build_earnings_summary(record, stock=""):
    record = record or {}
    if not record:
        return {"available": False, "stock": stock, "message": "暂无该股票的业绩快报。"}
    revenue_yoy = _pick(record, REVENUE_YOY_KEYS)
    profit_yoy = _pick(record, PROFIT_YOY_KEYS)
    period = _pick_text(record, PERIOD_KEYS)

    if profit_yoy is None:
        return {"available": False, "stock": stock, "message": "业绩快报缺少净利润同比数据。"}
    if profit_yoy >= BEAT_PROFIT_YOY:
        surprise, polarity = "超预期", "positive"
    elif profit_yoy < MISS_PROFIT_YOY:
        surprise, polarity = "不及预期", "negative"
    else:
        surprise, polarity = "符合预期", "neutral"

    headline = (
        (period + " " if period else "") + "净利润同比 " + f"{profit_yoy:+.1f}%"
        + ("，营收同比 " + f"{revenue_yoy:+.1f}%" if revenue_yoy is not None else "")
        + "，判定" + surprise + "。"
    )
    return {"available": True, "stock": stock, "period": period,
            "revenue_yoy": round(revenue_yoy, 2) if revenue_yoy is not None else None,
            "profit_yoy": round(profit_yoy, 2), "surprise": surprise,
            "polarity": polarity, "headline": headline}


def _recent_report_period():
    # Most recent quarter-end (rough; the data source tolerates a nearby date).
    now = datetime.now()
    for month, day in ((12, 31), (9, 30), (6, 30), (3, 31)):
        candidate = datetime(now.year, month, day)
        if candidate <= now:
            return candidate.strftime("%Y%m%d")
    return datetime(now.year - 1, 12, 31).strftime("%Y%m%d")


def _pick(record, keys):
    for key in keys:
        if key in record:
            value = _to_float(record.get(key), None)
            if value is not None:
                return value
    return None


def _pick_text(record, keys):
    for key in keys:
        if record.get(key):
            return str(record.get(key))[:10]
    return ""


def _find_key(columns, candidates):
    cols = list(columns)
    for candidate in candidates:
        if candidate in cols:
            return candidate
    return None


def _safe(fn, timeout_seconds):
    result, error = run_daemon_timeout(fn, timeout_seconds)
    if error is None:
        return result, None
    if error == "请求超时":
        return None, error
    return None, str(error)[:120]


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


def _parse_dt(value):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value or "").strip(), fmt)
        except ValueError:
            continue
    return None


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
