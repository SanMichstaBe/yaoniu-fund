"""
Application-level data-source health center.

Aggregates the freshness of the local data the app relies on (fund NAV,
market valuation, portfolio snapshot, cached news) into one readable health
view, and tracks per-source news-fetch outcomes so silent failures become
visible. Read-only over the data files; it only records news-fetch status.
"""

import os
from datetime import datetime, timedelta

from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file
from yaoniu_fund.infrastructure.storage.paths import DATA_DIR

# Freshness thresholds. NAV updates only on trading days, so allow a few days.
NAV_STALE_DAYS = 3
VALUATION_STALE_DAYS = 2
SNAPSHOT_STALE_DAYS = 2
NEWS_CACHE_HOURS = 6
FUND_FLOW_CACHE_HOURS = 6
EARNINGS_CACHE_HOURS = 24
APP_DIR = DATA_DIR

STATUS_FRESH = "fresh"
STATUS_STALE = "stale"
STATUS_MISSING = "missing"

STATUS_LABELS = {
    STATUS_FRESH: "新鲜",
    STATUS_STALE: "偏旧",
    STATUS_MISSING: "缺失",
}

# News fetch source keys map to the AkshareNewsFetcher methods.
NEWS_SOURCE_LABELS = {
    "stock_news": "重仓股新闻",
    "macro_news": "CCTV宏观新闻",
    "global_news": "全球快讯",
}


class NewsFetchStatusManager:
    def __init__(self, path="news_fetch_status.json"):
        self.path = path
        self.data = self._load()

    def _load(self):
        data = load_json_file(self.path, {"sources": {}})
        if not isinstance(data, dict) or not isinstance(data.get("sources"), dict):
            return {"sources": {}}
        return data

    def _save(self):
        save_json_file(self.path, self.data)

    def record(self, source, ok, error=""):
        source = str(source or "").strip()
        if not source:
            return None
        sources = self.data.setdefault("sources", {})
        entry = sources.setdefault(source, {
            "source": source,
            "last_success_at": "",
            "last_error_at": "",
            "last_error": "",
            "consecutive_failures": 0,
        })
        now = _now()
        if ok:
            entry["last_success_at"] = now
            entry["consecutive_failures"] = 0
        else:
            entry["last_error_at"] = now
            entry["last_error"] = str(error or "未知错误")[:200]
            entry["consecutive_failures"] = int(entry.get("consecutive_failures", 0)) + 1
        self._save()
        return entry

    def record_many(self, outcomes):
        for outcome in outcomes or []:
            try:
                source, ok, error = outcome
            except (TypeError, ValueError):
                continue
            self.record(source, ok, error)

    def list_status(self):
        result = []
        for entry in self.data.get("sources", {}).values():
            item = dict(entry)
            item["label"] = NEWS_SOURCE_LABELS.get(item.get("source"), item.get("source", ""))
            item["healthy"] = int(item.get("consecutive_failures", 0)) == 0 and bool(item.get("last_success_at"))
            result.append(item)
        result.sort(key=lambda x: x.get("label", ""))
        return result


def build_data_health(
    portfolio_value=None,
    valuation_path="valuation_history.json",
    snapshot_path="portfolio_snapshot_history.json",
    news_cache_path="news_attribution_cache.json",
    news_status=None,
    fund_flow_cache_path="fund_flow_cache.json",
    earnings_cache_dir=None,
    now=None,
):
    now = now or datetime.now()
    sources = [
        _nav_health(portfolio_value, now),
        _valuation_health(valuation_path, now),
        _snapshot_health(snapshot_path, now),
        _news_cache_health(news_cache_path, now),
        _fund_flow_health(fund_flow_cache_path, now),
        _earnings_health(earnings_cache_dir, now),
    ]
    # 去掉未生成（missing）的可选数据源，避免健康面板被空项占满。
    sources = [s for s in sources if s is not None]
    news_sources = news_status if news_status is not None else NewsFetchStatusManager().list_status()
    return {
        "generated_at": _fmt_dt(now),
        "sources": sources,
        "news_sources": news_sources,
        "summary": _health_summary(sources, news_sources),
    }


def _nav_health(portfolio_value, now):
    holdings = (portfolio_value or {}).get("holdings", []) or []
    dated = []
    for holding in holdings:
        parsed = _parse_dt(holding.get("nav_date"))
        if parsed:
            dated.append((parsed, holding))
    if not dated:
        return _source("nav", "基金净值", "", STATUS_MISSING, "无持仓或净值日期不可用")
    oldest_dt, oldest_holding = min(dated, key=lambda pair: pair[0])
    age = (now.date() - oldest_dt.date()).days
    stale_count = sum(1 for dt, _ in dated if (now.date() - dt.date()).days > NAV_STALE_DAYS)
    status = STATUS_STALE if age > NAV_STALE_DAYS else STATUS_FRESH
    detail = str(len(dated)) + " 只有净值日期，最旧为 " + str(oldest_holding.get("name", "") or oldest_holding.get("code", "")) + "（" + _age_text(age) + "）"
    if stale_count:
        detail += "，其中 " + str(stale_count) + " 只偏旧"
    return _source("nav", "基金净值", oldest_dt.strftime("%Y-%m-%d"), status, detail)


def _valuation_health(path, now):
    data = load_json_file(path, {})
    records = (data or {}).get("market", []) if isinstance(data, dict) else []
    last = _parse_dt(records[-1].get("date")) if records else None
    if not last:
        return _source("valuation", "市场估值", "", STATUS_MISSING, "暂无市场估值记录")
    age = (now.date() - last.date()).days
    status = STATUS_STALE if age > VALUATION_STALE_DAYS else STATUS_FRESH
    return _source("valuation", "市场估值", last.strftime("%Y-%m-%d %H:%M"), status, "最近更新 " + _age_text(age))


def _snapshot_health(path, now):
    data = load_json_file(path, {})
    snapshots = (data or {}).get("snapshots", []) if isinstance(data, dict) else []
    last = _parse_dt(snapshots[-1].get("date")) if snapshots else None
    if not last:
        return _source("snapshot", "组合快照", "", STATUS_MISSING, "暂无组合快照（首次打开周/月复盘后生成）")
    age = (now.date() - last.date()).days
    status = STATUS_STALE if age > SNAPSHOT_STALE_DAYS else STATUS_FRESH
    return _source("snapshot", "组合快照", last.strftime("%Y-%m-%d"), status,
                   str(len(snapshots)) + " 条快照，最近 " + _age_text(age))


def _news_cache_health(path, now):
    data = load_json_file(path, {"items": {}})
    items = (data or {}).get("items", {}) if isinstance(data, dict) else {}
    if not items:
        return _source("news_cache", "新闻缓存", "", STATUS_MISSING, "暂无新闻缓存（按基金查询后生成）")
    cached_times = [_parse_dt(entry.get("cached_at")) for entry in items.values()]
    cached_times = [dt for dt in cached_times if dt]
    if not cached_times:
        return _source("news_cache", "新闻缓存", "", STATUS_MISSING, "新闻缓存无有效时间戳")
    newest = max(cached_times)
    expired = sum(1 for dt in cached_times if now - dt > timedelta(hours=NEWS_CACHE_HOURS))
    status = STATUS_STALE if now - newest > timedelta(hours=NEWS_CACHE_HOURS) else STATUS_FRESH
    detail = str(len(cached_times)) + " 条缓存，最新 " + _age_text_hours(now - newest)
    if expired:
        detail += "，" + str(expired) + " 条已过期"
    return _source("news_cache", "新闻缓存", newest.strftime("%Y-%m-%d %H:%M"), status, detail)


def _fund_flow_health(path, now):
    """大盘主力资金流缓存新鲜度；未生成时返回 None（可选数据源，不占面板）。"""
    import os
    if not os.path.exists(path):
        return None
    data = load_json_file(path, {})
    cached_at = _parse_dt((data or {}).get("cached_at")) if isinstance(data, dict) else None
    if not cached_at:
        return None
    status = STATUS_STALE if now - cached_at > timedelta(hours=FUND_FLOW_CACHE_HOURS) else STATUS_FRESH
    return _source("fund_flow", "主力资金流", cached_at.strftime("%Y-%m-%d %H:%M"),
                   status, "大盘资金流缓存，最近 " + _age_text_hours(now - cached_at))


def _earnings_health(cache_dir, now):
    """重仓股业绩快报缓存新鲜度；扫描 earnings_*.json 取最新 cached_at。"""
    import glob
    cache_dir = cache_dir or str(APP_DIR)
    files = glob.glob(os.path.join(cache_dir, "earnings_*.json"))
    if not files:
        return None
    newest_dt = None
    count = 0
    for fp in files:
        data = load_json_file(fp, {})
        cached_at = _parse_dt((data or {}).get("cached_at")) if isinstance(data, dict) else None
        if cached_at:
            count += 1
            if newest_dt is None or cached_at > newest_dt:
                newest_dt = cached_at
    if not newest_dt:
        return None
    status = STATUS_STALE if now - newest_dt > timedelta(hours=EARNINGS_CACHE_HOURS) else STATUS_FRESH
    return _source("earnings", "业绩快报", newest_dt.strftime("%Y-%m-%d %H:%M"),
                   status, str(count) + " 只重仓股业绩缓存，最新 " + _age_text_hours(now - newest_dt))


def _health_summary(sources, news_sources):
    fresh = sum(1 for s in sources if s["status"] == STATUS_FRESH)
    stale = sum(1 for s in sources if s["status"] == STATUS_STALE)
    missing = sum(1 for s in sources if s["status"] == STATUS_MISSING)
    failing = [s for s in (news_sources or []) if not s.get("healthy") and s.get("last_error_at")]
    if stale or failing:
        tone = "warning"
        bits = []
        if stale:
            bits.append(str(stale) + " 项数据偏旧")
        if failing:
            bits.append(str(len(failing)) + " 个新闻源近期抓取失败")
        headline = "需要留意：" + "、".join(bits) + "。"
    elif missing and not fresh:
        tone = "neutral"
        headline = "数据尚未生成，使用一段时间后会逐步积累。"
    else:
        tone = "good"
        headline = "数据状态良好，" + str(fresh) + " 项数据新鲜。"
    return {
        "tone": tone,
        "headline": headline,
        "fresh": fresh,
        "stale": stale,
        "missing": missing,
        "failing_news_sources": len(failing),
    }


def _source(key, name, last_update, status, detail):
    return {
        "key": key,
        "name": name,
        "last_update": last_update,
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        "detail": detail,
    }


def _age_text(days):
    if days <= 0:
        return "今天"
    if days == 1:
        return "1 天前"
    return str(days) + " 天前"


def _age_text_hours(delta):
    hours = delta.total_seconds() / 3600
    if hours < 1:
        return "不到 1 小时前"
    if hours < 24:
        return str(int(hours)) + " 小时前"
    return str(int(hours // 24)) + " 天前"


def _parse_dt(value):
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _fmt_dt(value):
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
