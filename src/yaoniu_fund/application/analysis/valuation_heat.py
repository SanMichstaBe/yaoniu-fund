"""
Valuation and market-heat context for "am I chasing the top?" questions.

This module reuses the existing market sentiment and price-percentile signals
(it does NOT add realtime news or true PE/PB valuation) and turns them into a
structured "valuation_heat" context that tells the AI assistant whether a fund
sits in an overheated / chase-the-top zone. Theme inference is shared with
market_attribution to keep a single source of truth.
"""

from datetime import datetime

from yaoniu_fund.application.analysis.market_attribution import infer_fund_themes

# Theme -> representative A-share index used to estimate an industry-level price
# percentile. Only indices that get_valuation_percentile can fetch are listed.
# Overseas / bond themes have no A-share percentile and are skipped on purpose.
THEME_VALUATION_INDEX = {
    "tech": {"code": "399006", "symbol": "sz399006", "name": "创业板指"},
    "growth": {"code": "399006", "symbol": "sz399006", "name": "创业板指"},
    "new_energy": {"code": "399006", "symbol": "sz399006", "name": "创业板指"},
    "healthcare": {"code": "000905", "symbol": "sh000905", "name": "中证500"},
    "consumer": {"code": "000300", "symbol": "sh000300", "name": "沪深300"},
    "finance": {"code": "000300", "symbol": "sh000300", "name": "沪深300"},
    "cycle": {"code": "000905", "symbol": "sh000905", "name": "中证500"},
    "broad": {"code": "000300", "symbol": "sh000300", "name": "沪深300"},
    "mid_small": {"code": "000905", "symbol": "sh000905", "name": "中证500"},
}

MARKET_INDEX = {"code": "000300", "symbol": "sh000300", "name": "沪深300"}


def get_valuation_heat(
    fund_name,
    fund_code="",
    themes=None,
    sentiment_provider=None,
    valuation_provider=None,
):
    """Return a structured valuation/heat summary judging chase-the-top risk.

    sentiment_provider() -> dict like {'score', 'level', 'description'}
    valuation_provider(index_code, symbol) -> dict like {'price_percentile', 'level'}
    Both default to the shared TechFundAnalyzer instance and degrade gracefully.
    """
    fund_name = str(fund_name or "")
    sentiment_provider, valuation_provider = _resolve_providers(sentiment_provider, valuation_provider)

    if themes is None:
        themes = infer_fund_themes(fund_name)

    sentiment = _normalize_sentiment(_safe_call(sentiment_provider))
    market_valuation = _normalize_valuation(
        _safe_call(valuation_provider, MARKET_INDEX["code"], MARKET_INDEX["symbol"]),
        MARKET_INDEX["name"],
    )
    theme_valuations = _collect_theme_valuations(themes, valuation_provider)

    heat_score, heat_level, chase_risk = _assess_chase_risk(sentiment, market_valuation, theme_valuations)
    summary = _build_heat_summary(fund_name, heat_level, chase_risk, sentiment, market_valuation, theme_valuations)

    return {
        "fund_code": str(fund_code or ""),
        "fund_name": fund_name,
        "sentiment": sentiment,
        "market_valuation": market_valuation,
        "theme_valuations": theme_valuations,
        "heat_score": round(heat_score, 1),
        "heat_level": heat_level,
        "chase_risk": chase_risk,
        "summary": summary,
        "data_scope": "热度判断基于短期市场情绪和指数价格分位；价格分位为价格区间近似，不等同于真实PE/PB估值，也未包含实时新闻或盘中行情。",
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _collect_theme_valuations(themes, valuation_provider):
    """Price percentile for each theme's representative A-share index (deduped)."""
    seen = set()
    result = []
    for theme in themes or []:
        mapping = THEME_VALUATION_INDEX.get(theme.get("key"))
        if not mapping or mapping["symbol"] in seen:
            continue
        seen.add(mapping["symbol"])
        valuation = _normalize_valuation(
            _safe_call(valuation_provider, mapping["code"], mapping["symbol"]),
            mapping["name"],
        )
        if valuation.get("available"):
            valuation["theme"] = theme.get("label", "")
            result.append(valuation)
    return result[:3]


def _assess_chase_risk(sentiment, market_valuation, theme_valuations):
    """Blend sentiment with the hottest relevant percentile into a heat score."""
    sentiment_score = _to_float(sentiment.get("score"), 50)

    percentiles = []
    if market_valuation.get("available"):
        percentiles.append(_to_float(market_valuation.get("percentile"), 50))
    for item in theme_valuations:
        percentiles.append(_to_float(item.get("percentile"), 50))
    hottest_percentile = max(percentiles) if percentiles else 50

    # Weight the price level higher than mood; price location is the harder fact.
    heat_score = sentiment_score * 0.4 + hottest_percentile * 0.6

    if heat_score >= 75:
        return heat_score, "过热", "high"
    if heat_score >= 60:
        return heat_score, "偏热", "medium"
    if heat_score >= 40:
        return heat_score, "中性", "low"
    return heat_score, "偏冷", "low"


def _build_heat_summary(fund_name, heat_level, chase_risk, sentiment, market_valuation, theme_valuations):
    subject = fund_name or "这只基金"
    sentiment_level = sentiment.get("level", "中性")

    hottest = None
    candidates = [v for v in [market_valuation] + theme_valuations if v.get("available")]
    if candidates:
        hottest = max(candidates, key=lambda v: _to_float(v.get("percentile"), 0))

    if not hottest:
        return (
            subject
            + " 暂无可用的指数价格分位，仅能依据市场情绪("
            + sentiment_level
            + ")粗略判断热度，请结合基金自身回撤位置谨慎决策。"
        )

    zone_text = {
        "high": "当前处于偏追高区域，新增需更谨慎",
        "medium": "当前热度偏高，适合分批而非一次性追入",
        "low": "当前不属于明显追高区，但仍需结合基金自身位置判断",
    }[chase_risk]

    return (
        subject
        + " 所处市场整体热度为「"
        + heat_level
        + "」：情绪为"
        + sentiment_level
        + "，"
        + hottest.get("name", "相关指数")
        + " 价格分位约 "
        + str(round(_to_float(hottest.get("percentile"), 0)))
        + "%（"
        + hottest.get("level", "")
        + "）。"
        + zone_text
        + "；这是市场/行业层面的辅助判断，不等同于个股估值或实时事件。"
    )


def _resolve_providers(sentiment_provider, valuation_provider):
    if sentiment_provider and valuation_provider:
        return sentiment_provider, valuation_provider
    analyzer = None
    if sentiment_provider is None or valuation_provider is None:
        try:
            from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer

            analyzer = TechFundAnalyzer()
        except Exception:
            analyzer = None
    if sentiment_provider is None:
        sentiment_provider = analyzer.get_market_sentiment if analyzer is not None else (lambda: {})
    if valuation_provider is None:
        valuation_provider = (
            analyzer.get_valuation_percentile if analyzer is not None else (lambda index_code="000300", symbol=None: {})
        )
    return sentiment_provider, valuation_provider


def _normalize_sentiment(data):
    data = data or {}
    return {
        "score": round(_to_float(data.get("score"), 50), 1),
        "level": data.get("level", "中性"),
        "description": data.get("description", ""),
    }


def _normalize_valuation(data, name):
    data = data or {}
    percentile = data.get("price_percentile", data.get("pe_percentile"))
    available = percentile is not None
    return {
        "name": name,
        "percentile": round(_to_float(percentile, 50), 1),
        "level": data.get("level", "中性"),
        "available": available,
    }


def _safe_call(func, *args):
    try:
        return func(*args)
    except Exception:
        return {}


def _to_float(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)
