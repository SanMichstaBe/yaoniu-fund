"""
News and event attribution for fund explanations.

The module fetches news only on explicit user action. It ranks events by
explainable links to public fund holdings, industries and themes, and degrades
cleanly when remote sources are slow or unavailable.
"""

import hashlib
import re
from datetime import datetime, timedelta

import akshare as ak
import pandas as pd

from yaoniu_fund.application.analysis.market_attribution import THEME_RULES
from yaoniu_fund.infrastructure.runtime.timeout import run_daemon_timeout
from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

DATA_SCOPE = (
    "新闻事件归因基于用户主动触发的联网查询、公开重仓股/行业/主题关键词和可用新闻源；"
    "新闻只作为可能相关的事件线索，不等同于确认涨跌原因，不包含盘中实时交易数据。"
)


class AkshareNewsFetcher:
    def stock_news(self, symbol):
        return ak.stock_news_em(symbol=str(symbol))

    def macro_news(self, date):
        return ak.news_cctv(date=date)

    def global_news(self):
        if hasattr(ak, "stock_info_global_cls"):
            return ak.stock_info_global_cls(symbol="全部")
        return pd.DataFrame()


def get_news_attribution(
    fund_name,
    fund_code="",
    market_attribution=None,
    holdings_analysis=None,
    fetcher=None,
    cache_path="news_attribution_cache.json",
    cache_hours=6,
    timeout_seconds=8,
    max_items=5,
    status_path="news_fetch_status.json",
    ai_config=None,
    tag_direction=False,
):
    market_attribution = market_attribution or {}
    targets = build_news_targets(fund_name, market_attribution, holdings_analysis)
    cache_key = _cache_key(fund_code, fund_name, targets)
    cached = _load_cache(cache_path, cache_key, cache_hours)
    if cached:
        cached["from_cache"] = True
        return cached

    fetcher = fetcher or AkshareNewsFetcher()
    status_sink = []
    raw_items = _fetch_news_items(fetcher, targets, timeout_seconds, status_sink=status_sink)
    _record_fetch_status(status_path, status_sink)
    ranked = rank_news_items(raw_items, targets, max_items=max_items)

    direction_meta = {"tagged": False}
    if tag_direction and ranked and ai_config:
        ranked, direction_meta = _tag_news_direction(ranked, ai_config)
    result = {
        "fund_code": str(fund_code or ""),
        "fund_name": str(fund_name or ""),
        "targets": targets,
        "items": ranked,
        "available": bool(ranked),
        "summary": build_news_summary(fund_name, ranked, targets),
        "direction_tagged": direction_meta,
        "data_scope": DATA_SCOPE,
        "from_cache": False,
        "updated_at": _now(),
    }
    _save_cache(cache_path, cache_key, result)
    return result


def _tag_news_direction(items, ai_config):
    try:
        from yaoniu_fund.infrastructure.providers.ai_provider import tag_news_direction

        return tag_news_direction(items, config=ai_config)
    except Exception as exc:
        return items, {"tagged": False, "fallback_reason": str(exc)[:120]}


def build_news_targets(fund_name, market_attribution=None, holdings_analysis=None):
    market_attribution = market_attribution or {}
    holding_attr = market_attribution.get("holding_attribution") or {}
    holdings_analysis = holdings_analysis or {}

    holdings = []
    source_holdings = holding_attr.get("top_holdings") or holdings_analysis.get("top5") or []
    for item in source_holdings[:5]:
        name = str(item.get("name", "")).strip()
        code = str(item.get("code", "")).strip()
        pct = _to_float(item.get("pct"))
        if name or code:
            holdings.append({"name": name, "code": code, "pct": pct})

    industries = []
    source_industries = holding_attr.get("top_industries") or []
    if not source_industries and holdings_analysis.get("industry_pct"):
        source_industries = [
            {"industry": name, "pct": pct}
            for name, pct in sorted(
                holdings_analysis.get("industry_pct", {}).items(),
                key=lambda row: _to_float(row[1]),
                reverse=True,
            )
        ]
    for item in source_industries[:4]:
        industry = str(item.get("industry", "")).strip()
        if industry:
            industries.append({"name": industry, "pct": _to_float(item.get("pct"))})

    themes = []
    for theme in (market_attribution.get("themes") or [])[:4]:
        if theme.get("label"):
            themes.append({"key": theme.get("key", ""), "label": theme.get("label", "")})

    keywords = _unique_keywords(
        [fund_name]
        + [item["name"] for item in holdings]
        + [item["code"] for item in holdings]
        + [item["name"] for item in industries]
        + [theme["label"] for theme in themes]
        + _theme_keywords(themes)
    )
    return {
        "holdings": holdings,
        "industries": industries,
        "themes": themes,
        "keywords": keywords[:24],
    }


# Earnings-event keywords. Order matters within each polarity: most specific first.
EARNINGS_POSITIVE = [
    "超预期",
    "预增",
    "大增",
    "激增",
    "扭亏为盈",
    "扭亏",
    "翻倍",
    "翻番",
    "创新高",
    "业绩大涨",
    "净利大增",
]
EARNINGS_NEGATIVE = [
    "不及预期",
    "低于预期",
    "预减",
    "大减",
    "巨亏",
    "预亏",
    "暴雷",
    "爆雷",
    "腰斩",
    "业绩下滑",
    "净利下滑",
    "亏损",
]
EARNINGS_NEUTRAL = [
    "业绩快报",
    "业绩预告",
    "财报",
    "年报",
    "中报",
    "半年报",
    "一季报",
    "三季报",
    "季报",
    "营收",
    "净利润",
    "归母净利",
    "业绩",
]
# A ranking bonus so earnings events are not crowded out of the top results.
EARNINGS_BONUS = 30


def classify_earnings(item):
    """Detect whether a news item is an earnings/results event and its signal."""
    text = str((item or {}).get("title", "")) + " " + str((item or {}).get("summary", ""))
    for signal in EARNINGS_POSITIVE:
        if signal in text:
            return {"is_earnings": True, "earnings_signal": signal, "earnings_polarity": "positive"}
    for signal in EARNINGS_NEGATIVE:
        if signal in text:
            return {"is_earnings": True, "earnings_signal": signal, "earnings_polarity": "negative"}
    for signal in EARNINGS_NEUTRAL:
        if signal in text:
            return {"is_earnings": True, "earnings_signal": signal, "earnings_polarity": "neutral"}
    return {"is_earnings": False}


def rank_news_items(raw_items, targets, max_items=5):
    ranked = []
    seen = set()
    for item in raw_items or []:
        normalized = normalize_news_item(item)
        title_key = normalized.get("title", "").strip()
        if not title_key or title_key in seen:
            continue
        seen.add(title_key)
        score, reasons = score_news_item(normalized, targets)
        if score <= 0:
            continue
        earnings = classify_earnings(normalized)
        if earnings["is_earnings"]:
            score += EARNINGS_BONUS
            reasons.append("财报事件：" + earnings["earnings_signal"])
            normalized.update(earnings)
        normalized["score"] = score
        normalized["reasons"] = reasons[:4]
        ranked.append(normalized)
    ranked.sort(key=lambda item: (item.get("score", 0), item.get("published_at", "")), reverse=True)
    return ranked[:max_items]


def score_news_item(item, targets):
    text = (str(item.get("title", "")) + " " + str(item.get("summary", ""))).upper()
    score = 0
    match_score = 0
    reasons = []

    for holding in targets.get("holdings", []) or []:
        matched = False
        name = str(holding.get("name", "")).upper()
        code = _plain_stock_code(holding.get("code"))
        if name and name in text:
            matched = True
        if code and code in text:
            matched = True
        if matched:
            add = 70 + min(20, _to_float(holding.get("pct")) / 2)
            score += add
            match_score += add
            reasons.append("命中重仓股：" + (holding.get("name") or holding.get("code", "")))

    for industry in targets.get("industries", []) or []:
        name = str(industry.get("name", "")).upper()
        if name and name in text:
            add = 35 + min(10, _to_float(industry.get("pct")) / 5)
            score += add
            match_score += add
            reasons.append("命中重仓行业：" + industry.get("name", ""))

    for theme in targets.get("themes", []) or []:
        label = str(theme.get("label", "")).upper()
        if label and label in text:
            score += 25
            match_score += 25
            reasons.append("命中基金主题：" + theme.get("label", ""))

    for keyword in targets.get("keywords", []) or []:
        keyword_text = str(keyword or "").upper()
        if len(keyword_text) >= 2 and keyword_text in text:
            score += 8
            match_score += 8

    if match_score <= 0:
        return 0, []
    recency = _recency_score(item.get("published_at"))
    score += recency
    if recency:
        reasons.append("近期新闻")
    return round(score, 2), _dedupe_strings(reasons)


def normalize_news_item(item):
    if isinstance(item, dict):
        data = item
    else:
        data = {}
    title = _first_present(data, ["title", "新闻标题", "标题", "资讯标题", "content_title"])
    summary = _first_present(data, ["summary", "新闻内容", "内容", "摘要", "资讯内容"])
    source = _first_present(data, ["source", "文章来源", "来源", "媒体", "资讯来源"])
    published_at = _first_present(data, ["published_at", "发布时间", "时间", "日期", "date", "datetime"])
    url = _first_present(data, ["url", "新闻链接", "链接", "详情链接", "link"])
    return {
        "title": str(title or "").strip(),
        "summary": str(summary or "").strip()[:240],
        "source": str(source or "").strip(),
        "published_at": str(published_at or "").strip(),
        "url": str(url or "").strip(),
        "source_type": str(data.get("source_type", "")),
    }


def build_news_summary(fund_name, items, targets=None):
    if not items:
        return (
            str(fund_name or "这只基金")
            + " 暂未找到高相关新闻事件；当前仍应以指数、行业、公开重仓和基金净值变化做主要复盘依据。"
        )
    top = items[0]
    reason_text = "、".join(top.get("reasons", [])[:2]) or "命中基金暴露关键词"
    return (
        str(fund_name or "这只基金")
        + " 找到 "
        + str(len(items))
        + " 条可能相关事件，最高相关线索为「"
        + top.get("title", "")
        + "」，相关原因："
        + reason_text
        + "。这些新闻只能作为事件线索，不能单独确认涨跌原因。"
    )


def _fetch_news_items(fetcher, targets, timeout_seconds, status_sink=None):
    items = []
    stock_targets = [item for item in targets.get("holdings", []) if _plain_stock_code(item.get("code"))][:5]
    remaining = max(2, int(timeout_seconds))
    stock_ok = None  # None = no stock target attempted
    stock_err = ""
    for target in stock_targets:
        code = _plain_stock_code(target.get("code"))
        df, err = _call_with_timeout(fetcher.stock_news, remaining, code)
        items.extend(_records_from_df(df, "重仓股新闻", target))
        if df is not None:
            stock_ok = True
        else:
            stock_ok = bool(stock_ok)
            stock_err = err or stock_err
        remaining = max(1, remaining - 1)
        if remaining <= 1:
            break
    if status_sink is not None and stock_ok is not None:
        status_sink.append(("stock_news", bool(stock_ok), "" if stock_ok else stock_err))

    macro_df, macro_err = _call_with_timeout(fetcher.macro_news, 2, datetime.now().strftime("%Y%m%d"))
    items.extend(_records_from_df(macro_df, "宏观新闻", None))
    if status_sink is not None:
        status_sink.append(("macro_news", macro_df is not None, "" if macro_df is not None else (macro_err or "")))

    global_df, global_err = _call_with_timeout(fetcher.global_news, 2)
    items.extend(_records_from_df(global_df, "全球快讯", None))
    if status_sink is not None:
        status_sink.append(("global_news", global_df is not None, "" if global_df is not None else (global_err or "")))
    return items


def _records_from_df(df, source_type, target):
    if df is None:
        return []
    if isinstance(df, list):
        records = df
    elif hasattr(df, "to_dict"):
        records = df.head(20).to_dict("records")
    else:
        records = []
    result = []
    for record in records:
        item = dict(record)
        item["source_type"] = source_type
        if target:
            item["target_name"] = target.get("name", "")
            item["target_code"] = target.get("code", "")
        result.append(item)
    return result


def _record_fetch_status(status_path, status_sink):
    if not status_sink:
        return
    try:
        from yaoniu_fund.application.data_health import NewsFetchStatusManager

        NewsFetchStatusManager(path=status_path).record_many(status_sink)
    except Exception:
        # Status recording is best-effort; never let it break news attribution.
        pass


def _call_with_timeout(fn, timeout_seconds, *args):
    """Return (result, error). error is None on success, else a short reason."""
    result, error = run_daemon_timeout(fn, timeout_seconds, *args)
    if error is None:
        return result, None
    if error == "请求超时":
        return None, error
    return None, str(error)[:120]


def _load_cache(path, key, cache_hours):
    cache = load_json_file(path, {"items": {}})
    entry = (cache.get("items") or {}).get(key)
    if not entry:
        return None
    created_at = _parse_datetime(entry.get("cached_at"))
    if not created_at or datetime.now() - created_at > timedelta(hours=cache_hours):
        return None
    return entry.get("result")


def _save_cache(path, key, result):
    cache = load_json_file(path, {"items": {}})
    items = cache.setdefault("items", {})
    items[key] = {"cached_at": _now(), "result": result}
    if len(items) > 120:
        for old_key in list(items.keys())[:-120]:
            items.pop(old_key, None)
    save_json_file(path, cache)


def _cache_key(fund_code, fund_name, targets):
    seed = str(fund_code or "") + "|" + str(fund_name or "") + "|" + "|".join(targets.get("keywords", [])[:16])
    today = datetime.now().strftime("%Y-%m-%d")
    return today + "-" + hashlib.md5(seed.encode("utf-8")).hexdigest()[:16]


def _theme_keywords(themes):
    keys = {theme.get("key") for theme in themes or []}
    words = []
    for key, _label, keywords in THEME_RULES:
        if key in keys:
            words.extend(keywords[:5])
    return words


def _unique_keywords(values):
    result = []
    seen = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        result.append(text)
        seen.add(text)
    return result


def _first_present(data, keys):
    for key in keys:
        if key in data and data.get(key) not in [None, ""]:
            return data.get(key)
    return ""


def _plain_stock_code(value):
    text = str(value or "").strip()
    match = re.search(r"(\d{6})", text)
    return match.group(1) if match else ""


def _recency_score(value):
    parsed = _parse_datetime(value)
    if not parsed:
        return 0
    days = (datetime.now().date() - parsed.date()).days
    if days <= 1:
        return 20
    if days <= 3:
        return 12
    if days <= 7:
        return 6
    return 0


def _parse_datetime(value):
    text = str(value or "").strip()
    if not text:
        return None
    candidates = [text, text[:19], text[:16], text[:10], text[:8]]
    formats = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y%m%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"]
    for candidate in candidates:
        for fmt in formats:
            try:
                return datetime.strptime(candidate, fmt)
            except ValueError:
                continue
    return None


def _dedupe_strings(values):
    result = []
    seen = set()
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            result.append(text)
            seen.add(text)
    return result


def _to_float(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
