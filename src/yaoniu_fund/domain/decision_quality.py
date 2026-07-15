"""
Decision data-quality domain helpers.

This module turns the many local data-source states into one compact payload
for the AI decision brain and UI. It does not make investment decisions.
"""


LEVEL_LABELS = {
    "high": "高可信",
    "medium": "中可信",
    "low": "低可信",
}


def build_decision_data_quality(
    *,
    portfolio_value=None,
    fund_analysis=None,
    market_attribution=None,
    valuation_heat=None,
    news_attribution=None,
    data_health=None,
):
    """Build a compact data-quality summary for a decision context."""
    score = 100
    reasons = []
    missing = []
    warnings = []

    fund_analysis = fund_analysis or {}
    portfolio_value = portfolio_value or {}
    market_attribution = market_attribution or {}
    valuation_heat = valuation_heat or {}
    news_attribution = news_attribution or {}
    data_health = data_health or {}

    holdings = portfolio_value.get("holdings", []) if isinstance(portfolio_value, dict) else []

    if fund_analysis.get("_analysis_error"):
        score -= 40
        warnings.append("基金分析失败：" + str(fund_analysis.get("_analysis_error"))[:80])
    elif fund_analysis:
        reasons.append("基金分析可用")
    elif not holdings:
        score -= 5
        reasons.append("无持仓场景，候选基金逐只分析")
    else:
        score -= 30
        missing.append("基金分析")

    if holdings:
        dated = [h for h in holdings if h.get("nav_date")]
        if dated:
            reasons.append("持仓净值日期可检查")
        else:
            score -= 15
            warnings.append("持仓缺少净值日期")
    elif portfolio_value:
        reasons.append("组合为空或仅做候选判断")
    else:
        score -= 10
        missing.append("组合市值")

    health_summary = data_health.get("summary") if isinstance(data_health, dict) else {}
    if health_summary:
        stale = int(health_summary.get("stale") or 0)
        failing = int(health_summary.get("failing_news_sources") or 0)
        missing_count = int(health_summary.get("missing") or 0)
        if stale:
            score -= min(30, stale * 10)
            warnings.append(str(stale) + " 项基础数据偏旧")
        if failing:
            score -= min(20, failing * 8)
            warnings.append(str(failing) + " 个新闻源近期失败")
        if missing_count and not health_summary.get("fresh"):
            score -= 10
            missing.append("基础健康数据")
        if not stale and not failing:
            reasons.append("基础数据健康状态良好")

    if market_attribution.get("summary"):
        reasons.append("市场/主题归因可用")
    else:
        score -= 10
        missing.append("市场归因")

    if valuation_heat.get("summary") or valuation_heat.get("heat_level"):
        reasons.append("估值热度可用")
    else:
        score -= 10
        missing.append("估值热度")

    if news_attribution.get("available"):
        reasons.append("新闻事件线索可用")
        if news_attribution.get("from_cache"):
            warnings.append("新闻结果来自缓存")
    else:
        score -= 8
        missing.append("实时新闻")

    score = max(0, min(100, int(round(score))))
    if score >= 80:
        level = "high"
    elif score >= 55:
        level = "medium"
    else:
        level = "low"

    if level == "high":
        summary = "数据底座较完整，可供远程 AI 综合判断。"
    elif level == "medium":
        summary = "部分数据缺失或偏旧，远程 AI 宜降低结论强度。"
    else:
        summary = "关键数据不足；是否仅观察由远程 AI 判断（本地不代做买卖结论）。"

    return {
        "level": level,
        "label": LEVEL_LABELS[level],
        "score": score,
        "summary": summary,
        "reasons": _unique(reasons)[:5],
        "missing": _unique(missing)[:6],
        "warnings": _unique(warnings)[:6],
    }


def _unique(items):
    result = []
    seen = set()
    for item in items or []:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result
