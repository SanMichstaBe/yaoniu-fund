"""
Unified decision engine — remote AI is the only judgement source.

Local code collects objective facts and never rewrites the AI action.
"""

from yaoniu_fund.application.fact_pack import build_fund_fact_signals


def get_unified_verdict(
    analysis, market=None, advice_style="平衡", holding_context=None, ai_config=None, advisor_context=None
):
    """Return a single coherent verdict for a fund from remote AI only.

    Args:
        analysis: dict from fund_analyzer.analyze() — objective metrics preferred.
        market: optional dict with valuation_percentile, sentiment_score.
        advice_style: "保守" / "平衡" / "激进"
        holding_context: optional holding facts for richer AI context.
        advisor_context: optional market/news/history facts.

    Returns:
        dict with keys: action, reasons, risk_warnings, source
    """
    signals = build_fund_fact_signals(
        analysis,
        market=market,
        holding_context=holding_context,
        advice_style=advice_style,
        advisor_context=advisor_context,
    )

    if not ai_config:
        return _ai_unavailable_verdict(signals, error="调用方未传入 ai_config，请检查调用路径或 AI 配置")
    try:
        from yaoniu_fund.infrastructure.providers.ai_provider import (
            get_unified_verdict as ai_verdict,
        )

        result = ai_verdict(signals, config=ai_config)
        if result and result.get("action"):
            verdict = dict(result)
            verdict["key_signals"] = _build_key_signals(signals)
            verdict["source"] = verdict.get("source") or "ai"
            return verdict
    except Exception as exc:
        return _ai_unavailable_verdict(signals, error=str(exc)[:120])

    return _ai_unavailable_verdict(signals)


def _ai_unavailable_verdict(signals, error=None):
    warnings = ["AI 决策大脑未启用或暂不可用，本地不会生成买入/加仓/卖出结论。"]
    if error:
        warnings.append("AI 调用失败：" + error)
    return {
        "action": "暂停决策",
        "reasons": ["等待 AI 综合判断"],
        "risk_warnings": warnings[:4],
        "source": "ai_unavailable",
        "summary": "AI 不可用，暂停生成投资建议。",
        "key_signals": _build_key_signals(signals or {}),
    }


def _num(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _build_key_signals(signals):
    """NAV statistics only — no local composite/entry/tech scores."""
    signals = signals or {}
    core = signals.get("core_stats") or {}
    metrics = signals.get("reference_metrics") or {}
    annual = _num(core.get("annual_return") or metrics.get("annual_return") or signals.get("annual_return"), 0)
    mdd = _num(core.get("max_drawdown") or metrics.get("max_drawdown") or signals.get("max_drawdown"), 0)
    sharpe = _num(core.get("sharpe") or metrics.get("sharpe") or signals.get("sharpe"), 0)
    r20 = core.get("return_20d")
    if r20 is None:
        r20 = metrics.get("return_20d")
    return {
        "annual_return_pct": round(annual * 100, 1),
        "max_drawdown_pct": round(abs(mdd) * 100, 1),
        "sharpe": round(sharpe, 2),
        "return_20d_pct": round(_num(r20, 0) * 100, 1) if r20 is not None else None,
        "from_high_pct": core.get("from_high_pct")
        if core.get("from_high_pct") is not None
        else metrics.get("from_high_pct"),
        "mode": signals.get("mode") or "facts_only",
    }
