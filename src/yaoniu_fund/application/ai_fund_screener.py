"""
Application-level explainable fund screening over existing analysis results.
"""


class AIFundScreener:
    """Rank already-analyzed fund candidates for a user preference."""

    def screen(
        self,
        candidates,
        risk_preference="平衡",
        objective="观察",
        exclude_codes=None,
        limit=10,
    ):
        exclude_codes = {str(code).strip() for code in (exclude_codes or []) if str(code).strip()}
        candidates = candidates or []

        items = []
        for candidate in candidates:
            code = str(candidate.get("code", "")).strip()
            if not code or code in exclude_codes:
                continue
            items.append(self._score_candidate(candidate, risk_preference, objective))

        items.sort(key=lambda item: item["ai_score"], reverse=True)
        items = items[:limit]

        if not items:
            return {
                "summary": "暂无符合条件的候选基金，可以放宽关键词或减少排除条件后再筛选。",
                "items": [],
            }

        top = items[0]
        return {
            "summary": (
                "AI 筛选优先关注 "
                + top["name"]
                + "（"
                + top["code"]
                + "），因为"
                + top["reason"]
                + "。"
            ),
            "items": items,
        }

    def _score_candidate(self, candidate, risk_preference, objective):
        score = _num(candidate.get("score"), 50)
        scan_score = _num(candidate.get("scan_score"), score)
        annual_return = _num(candidate.get("annual_return"), 0)
        max_drawdown = _num(candidate.get("max_drawdown"), 0)
        sharpe = _num(candidate.get("sharpe"), 0)
        tech_signal = str(candidate.get("tech_signal", "neutral"))
        source_keyword = str(candidate.get("source_keyword", "")).strip()
        drawdown = candidate.get("drawdown_analysis") or {}
        entry_score = _num(candidate.get("entry_score"), _num(drawdown.get("entry_score"), 50))
        current_drawdown = _num(drawdown.get("current_drawdown"), 0)
        momentum_5d = _num(candidate.get("momentum_5d"), 0)
        momentum_20d = _num(candidate.get("momentum_20d"), 0)

        drawdown_abs = abs(max_drawdown)
        entry_profile = _entry_profile(
            score=score,
            scan_score=scan_score,
            annual_return=annual_return,
            drawdown_abs=drawdown_abs,
            sharpe=sharpe,
            tech_signal=tech_signal,
            entry_score=entry_score,
            current_drawdown=current_drawdown,
            momentum_5d=momentum_5d,
            momentum_20d=momentum_20d,
        )
        ai_score = score * 0.45 + scan_score * 0.25 + entry_score * 0.20 + _momentum_score(momentum_5d, momentum_20d) * 0.10

        if risk_preference in ["稳健", "保守"]:
            ai_score += sharpe * 12
            ai_score -= drawdown_abs * 90
            ai_score += min(max(annual_return, -0.2), 0.25) * 20
        elif risk_preference == "激进":
            ai_score += annual_return * 45
            ai_score += sharpe * 5
            ai_score -= drawdown_abs * 25
        else:
            ai_score += annual_return * 30
            ai_score += sharpe * 8
            ai_score -= drawdown_abs * 45

        if tech_signal == "bullish":
            ai_score += 7
        elif tech_signal == "bearish":
            ai_score -= 8
        if entry_profile["type"] == "pullback":
            ai_score += 10
        elif entry_profile["type"] == "trend":
            ai_score += 8
        else:
            ai_score -= 8

        if objective == "定投":
            ai_score += sharpe * 4
            ai_score -= drawdown_abs * 20
        elif objective == "小额试仓":
            ai_score += 3 if tech_signal == "bullish" else 0
        elif objective == "替换持仓":
            ai_score += max(score - 70, 0) * 0.4

        ai_score = max(0, min(100, ai_score))
        risk_level = _risk_level(drawdown_abs, sharpe)
        action = _action(ai_score, risk_level, objective, entry_profile)
        reason = _reason(score, annual_return, drawdown_abs, sharpe, tech_signal, risk_preference, entry_profile)
        watch_points = _watch_points(risk_level, drawdown_abs, tech_signal, entry_profile)

        return {
            "code": str(candidate.get("code", "")),
            "name": candidate.get("name") or "基金" + str(candidate.get("code", "")),
            "source_keyword": source_keyword,
            "score": round(score, 1),
            "scan_score": round(scan_score, 1),
            "ai_score": round(ai_score, 1),
            "annual_return": annual_return,
            "max_drawdown": max_drawdown,
            "sharpe": round(sharpe, 2),
            "tech_signal": tech_signal,
            "entry_score": round(entry_score, 1),
            "current_drawdown": round(current_drawdown, 4),
            "momentum_5d": round(momentum_5d, 4),
            "momentum_20d": round(momentum_20d, 4),
            "entry_basis": entry_profile["label"],
            "entry_type": entry_profile["type"],
            "risk_level": risk_level,
            "action": action,
            "reason": reason,
            "watch_points": watch_points,
        }


def _num(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _risk_level(drawdown_abs, sharpe):
    if drawdown_abs <= 0.15 and sharpe >= 1:
        return "低"
    if drawdown_abs <= 0.25 and sharpe >= 0.6:
        return "中"
    return "高"


def _momentum_score(momentum_5d, momentum_20d):
    return max(0, min(100, 50 + momentum_5d * 500 + momentum_20d * 250))


def _entry_profile(
    score,
    scan_score,
    annual_return,
    drawdown_abs,
    sharpe,
    tech_signal,
    entry_score,
    current_drawdown,
    momentum_5d,
    momentum_20d,
):
    tech_bullish = tech_signal == "bullish"
    pullback_ready = (
        entry_score >= 70
        and current_drawdown <= -0.08
        and score >= 65
        and drawdown_abs <= 0.50
        and tech_signal != "bearish"
    )
    strong_trend = (
        scan_score >= 72
        and score >= 70
        and annual_return > 0.08
        and sharpe >= 0.6
        and drawdown_abs <= 0.35
        and (tech_bullish or momentum_20d >= 0.04)
        and momentum_5d >= -0.02
    )
    if pullback_ready:
        return {
            "type": "pullback",
            "label": "回调特征：回调评分较高，当前有一定回撤（客观特征，是否建仓由 AI 判断）。",
        }
    if strong_trend:
        return {
            "type": "trend",
            "label": "趋势特征：质量与动量相对较强，回撤不深（客观特征，是否建仓由 AI 判断）。",
        }
    return {
        "type": "watch",
        "label": "观察池：暂未同时满足回调到位或强趋势的客观特征。",
    }


def _action(ai_score, risk_level, objective, entry_profile):
    """Return a ranking/feature tag only — never a buy/sell recommendation."""
    if risk_level == "高":
        return "高波动特征"
    entry_type = entry_profile.get("type")
    if entry_type == "pullback":
        return "回调特征"
    if entry_type == "trend":
        return "趋势特征"
    if ai_score >= 75:
        return "高分观察"
    return "观察池"


def _reason(score, annual_return, drawdown_abs, sharpe, tech_signal, risk_preference, entry_profile):
    parts = []
    parts.append("综合评分" + str(round(score, 1)) + "分")
    entry_label = str(entry_profile.get("label", "")).rstrip("。")
    if entry_label:
        parts.append(entry_label)
    if annual_return > 0:
        parts.append("年化收益为正")
    if drawdown_abs <= 0.15:
        parts.append("回撤相对可控")
    elif drawdown_abs >= 0.25:
        parts.append("回撤压力较大")
    if sharpe >= 1:
        parts.append("夏普比率较好")
    if tech_signal == "bullish":
        parts.append("技术信号偏强")
    if risk_preference == "稳健":
        parts.append("更符合稳健筛选对回撤的要求")
    return "，".join(parts)


def _watch_points(risk_level, drawdown_abs, tech_signal, entry_profile):
    points = []
    if risk_level == "高":
        points.append("回撤风险偏高，不适合一次性重仓。")
    if entry_profile.get("type") == "watch":
        points.append("未满足回调到位或强趋势入场条件，先放观察池。")
    elif entry_profile.get("type") == "pullback":
        points.append("回调买点只是分批观察信号，不代表已经见底。")
    elif entry_profile.get("type") == "trend":
        points.append("强趋势基金可能继续涨，也可能回撤，首次只适合小额验证。")
    if drawdown_abs >= 0.2:
        points.append("需要等待回撤承受度确认。")
    if tech_signal == "bearish":
        points.append("技术信号偏弱，先观察趋势修复。")
    if not points:
        points.append("继续跟踪评分和市场热度变化。")
    return points
