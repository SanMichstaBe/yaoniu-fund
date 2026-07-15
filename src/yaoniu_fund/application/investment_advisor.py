"""
Daily investment advisor — AI-only decision entry point.

Local code builds a pure fact pack (holdings, market numbers, discipline line
levels, objective metrics, candidates). Remote AI returns the action list.
Local modules never invent buy/sell/add/dca conclusions.
"""

from yaoniu_fund.application.fact_pack import DATA_SCOPE, build_daily_fact_pack

KIND_META = {
    "stop_loss": {"label": "止损", "icon": "🔴", "order": 0},
    "take_profit": {"label": "止盈", "icon": "🟠", "order": 1},
    "drawdown": {"label": "止盈(回撤)", "icon": "🟠", "order": 1},
    "add": {"label": "加仓", "icon": "🟢", "order": 2},
    "dca": {"label": "定投", "icon": "🔵", "order": 3},
    "buy_new": {"label": "买入", "icon": "🟣", "order": 4},
    "watch_candidate": {"label": "观察", "icon": "⚪", "order": 5},
    "hold": {"label": "持有", "icon": "⚪", "order": 6},
    # A local coverage marker, never an investment conclusion.  Keep it after
    # real AI decisions so existing action ordering remains unchanged.
    "pending_ai": {"label": "待 AI 判断", "icon": "⏳", "order": 7},
}

_SELL_KINDS = {"stop_loss", "take_profit", "drawdown"}
_BUY_KINDS = {"add", "buy_new"}


def build_daily_advisor(
    portfolio_value,
    snapshots=None,
    advice_style="平衡",
    risk_manager=None,
    watch_candidates=None,
    invest_amount=0.0,
    capital_mode=None,
    sell_config=None,
    new_candidates=None,
    top_buy=5,
    analyze_fn=None,
    market=None,
    budget_breaches=None,
    ai_config=None,
    advisor_context=None,
):
    """Build today's decision list via remote AI from a pure fact pack."""
    portfolio_value = portfolio_value or {}
    holdings = portfolio_value.get("holdings", []) or []
    invest_amount = _to_float(invest_amount)

    fact_pack = build_daily_fact_pack(
        portfolio_value,
        snapshots=snapshots,
        advice_style=advice_style,
        risk_manager=risk_manager,
        watch_candidates=watch_candidates,
        new_candidates=new_candidates,
        invest_amount=invest_amount,
        sell_config=sell_config,
        analyze_fn=analyze_fn,
        market=market,
        budget_breaches=budget_breaches,
        advisor_context=advisor_context,
        # top_buy=0 means no auto market pool; still allow a modest user-watchlist size.
        top_candidates=max(0, int(top_buy)) if top_buy is not None else 8,
    )

    mc = _market_snapshot(market)
    data_quality = (advisor_context or {}).get("data_quality") or fact_pack.get("data_quality") or {}
    base = {
        "fact_pack": fact_pack,
        "advice_style": advice_style,
        "invest_amount": invest_amount,
        "reserve_amount": 0.0,
        "allocation_plan": {},
        "market": mc,
        "breach_count": len(budget_breaches or []),
        "data_scope": DATA_SCOPE,
        "data_quality": data_quality,
        "nav_freshness": fact_pack.get("nav_freshness"),
        "session": fact_pack.get("session"),
        "decision_source": "ai_unavailable",
    }

    if not _ai_decision_enabled(ai_config):
        return _paused_result(base, holdings, fact_pack, reason="未启用远程 AI 决策大脑")

    try:
        from yaoniu_fund.infrastructure.providers.ai_provider import decide_daily_portfolio

        decision = decide_daily_portfolio(fact_pack, config=ai_config)
    except Exception as exc:
        return _paused_result(base, holdings, fact_pack, reason=str(exc)[:120])

    if not decision:
        return _paused_result(base, holdings, fact_pack, reason="远程 AI 未返回有效决策")

    known = _known_fund_index(fact_pack)
    actions = []
    for raw in decision.get("actions") or []:
        item = _materialize_action(raw, known, invest_amount, data_quality)
        if item:
            actions.append(item)

    holds = []
    action_codes = {a["code"] for a in actions}
    for raw in decision.get("holds") or []:
        item = _materialize_action(raw, known, invest_amount, data_quality, force_kind="hold")
        if not item:
            continue
        # Never show both an action (e.g. add/sell) and hold for the same code —
        # that dual message confuses money decisions.
        if item["code"] in action_codes:
            continue
        holds.append(item)

    # A holding omitted by AI is an uncovered fact, not an implicit hold
    # decision.  Keep it in the existing ``holds`` collection for UI/schema
    # compatibility, but give it an explicit kind and provenance.
    covered = action_codes | {h["code"] for h in holds}
    uncovered_codes = []
    for h in fact_pack.get("portfolio", {}).get("holdings") or []:
        code = str(h.get("code") or "").strip()
        if not code or code in covered:
            continue
        holds.append(
            _action(
                "pending_ai",
                code,
                h.get("name") or code,
                _to_float(h.get("market_value")),
                _detail_from_metrics(h),
                headline="AI 本次未覆盖该持仓，待 AI 判断",
                reason="该持仓来自本地事实包，但本次 AI 响应未给出动作或持有结论；本地未代替 AI 推断。",
                risk_note="请刷新 AI 决策或在「我的组合」对单只持仓追问 AI。",
                priority="low",
                sources=["本地事实包"],
                profit_pct=_to_float(h.get("profit_pct")),
                confidence=_confidence("low", ["持仓在本地事实包中", "本次 AI 响应未覆盖", "本地未生成投资结论"]),
                decision_status="ai_not_covered",
                decision_source="local_fact_pack",
                ai_coverage_status="not_covered",
            )
        )
        uncovered_codes.append(code)
        covered.add(code)

    actions.sort(key=lambda a: (KIND_META[a["kind"]]["order"], _priority_rank(a["priority"]), -(a.get("amount") or 0)))
    holds.sort(key=lambda a: a.get("code") or "")

    pending_count = sum(1 for h in holds if h["kind"] == "pending_ai")
    counts = {
        "sell": sum(1 for a in actions if a["kind"] in _SELL_KINDS),
        "add": sum(1 for a in actions if a["kind"] == "add"),
        "dca": sum(1 for a in actions if a["kind"] == "dca"),
        "buy": sum(1 for a in actions if a["kind"] == "buy_new"),
        "watch": sum(1 for a in actions if a["kind"] == "watch_candidate"),
        "hold": sum(1 for h in holds if h["kind"] == "hold"),
        "pending": pending_count,
    }
    needs_amount = invest_amount <= 0 and any(a["kind"] in _BUY_KINDS and a.get("amount") is None for a in actions)

    headline = str(decision.get("headline") or "").strip()
    if not headline:
        headline = _default_headline(counts, advice_style, needs_amount)
    elif pending_count:
        headline = headline.rstrip("。； ") + (
            f"；本次 AI 响应未覆盖 {pending_count} 只持仓，待 AI 判断；本地未补写持有或买卖结论。"
        )

    provider = decision.get("provider") or "AI"
    primary = actions[0] if actions else None
    holding_codes = {
        str(h.get("code") or "").strip()
        for h in fact_pack.get("portfolio", {}).get("holdings") or []
        if str(h.get("code") or "").strip()
    }
    base.update(
        {
            "headline": headline,
            "actions": actions,
            "holds": holds,
            "counts": counts,
            "needs_amount": needs_amount,
            "decision_source": "ai",
            "provider": provider,
            "model": decision.get("model") or "",
            "generated_at": decision.get("generated_at") or "",
            "from_cache": bool(decision.get("from_cache")),
            "primary_action": primary,
            "ai_coverage": {
                "status": "partial" if pending_count else "complete",
                "holding_count": len(holding_codes),
                "covered_count": max(0, len(holding_codes) - pending_count),
                "uncovered_count": pending_count,
                "uncovered_codes": sorted(uncovered_codes),
            },
        }
    )
    return base


def check_critical_alerts(
    portfolio_value, snapshots=None, sell_config=None, alert_rules=None, sentiment=None, valuation=None
):
    """Surface raw discipline-line and user-rule facts for notifications.

    This is NOT an investment decision. It only reports that a user-configured
    numeric line or custom alert rule was crossed, so the user can open AI review.
    """
    from yaoniu_fund.domain.sell_discipline import build_sell_discipline

    holdings = (portfolio_value or {}).get("holdings", []) or []
    alerts = []

    sells = build_sell_discipline(holdings, snapshots=snapshots, config=sell_config)
    for sell in sells:
        types = {s["type"] for s in sell["signals"]}
        kind = "stop_loss" if "stop_loss" in types else ("take_profit" if "take_profit" in types else "drawdown")
        kind_label = {"stop_loss": "止损线", "take_profit": "止盈线", "drawdown": "盈利回撤线"}.get(kind, kind)
        alerts.append(
            {
                "fund_code": sell["code"],
                "fund_name": sell.get("name", sell["code"]),
                "alert_type": kind_label + "触发（事实）",
                "message": "用户设定纪律线被触及，请打开操作台让 AI 决策大脑判断如何处理。详情："
                + str(sell.get("action") or ""),
                "priority": "critical" if kind == "stop_loss" else "high",
                "details": {"signal_types": list(types), "judgement": "deferred_to_ai"},
            }
        )

    if alert_rules:
        from yaoniu_fund.application.alert_rules import evaluate_alert_rules

        rule_alerts = evaluate_alert_rules(alert_rules, sentiment or {}, valuation or {}, portfolio_value or {})
        alerts.extend(rule_alerts)

    priority = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    alerts.sort(key=lambda a: priority.get(a.get("priority", "low"), 3))
    return alerts


def prioritized_opportunities(advisor_result, top_n=5):
    actions = (advisor_result or {}).get("actions", [])
    opps = [a for a in actions if a.get("kind") in ("add", "buy_new", "dca")]
    return opps[: max(0, int(top_n))]


def _paused_result(base, holdings, fact_pack, reason=""):
    holds = []
    for h in fact_pack.get("portfolio", {}).get("holdings") or []:
        holds.append(
            _action(
                "pending_ai",
                str(h.get("code") or ""),
                h.get("name") or h.get("code") or "",
                _to_float(h.get("market_value")),
                _detail_from_metrics(h),
                headline="等待 AI 判断，暂不操作",
                reason="AI 决策大脑未启用或不可用；本地只展示持仓事实。",
                risk_note=reason or "启用远程 AI 后再生成今日动作。",
                priority="low",
                sources=["本地事实包"],
                profit_pct=_to_float(h.get("profit_pct")),
                confidence=_confidence("low", ["AI 不可用", "本地不生成买卖结论"]),
                decision_status="ai_unavailable",
                decision_source="local_fact_pack",
                ai_coverage_status="unavailable",
            )
        )
    candidate_actions = []
    for c in fact_pack.get("candidates") or []:
        candidate_actions.append(
            _action(
                "watch_candidate",
                str(c.get("code") or ""),
                c.get("name") or c.get("code") or "",
                0.0,
                _detail_from_metrics(c),
                headline="等待 AI 判断，暂不建仓",
                amount=None,
                amount_text="AI 不可用，本地不生成买入金额。",
                reason="候选仅作为事实列入观察池。",
                risk_note=reason or "启用远程 AI 后再判断是否建仓。",
                priority="low",
                sources=list(c.get("sources") or ["观察列表"]),
                confidence=_confidence("low", ["AI 不可用"]),
                decision_status="ai_unavailable",
                decision_source="local_fact_pack",
                ai_coverage_status="unavailable",
            )
        )
    counts = {
        "sell": 0,
        "add": 0,
        "dca": 0,
        "buy": 0,
        "watch": len(candidate_actions),
        "hold": 0,
        "pending": len(holds),
    }
    result = dict(base)
    result.update(
        {
            "headline": "AI 决策大脑未启用或不可用，今日暂停生成买卖建议。"
            + (("（" + reason + "）") if reason else ""),
            "actions": candidate_actions,
            "holds": holds,
            "counts": counts,
            "needs_amount": False,
            "decision_source": "ai_unavailable",
            "pause_reason": reason,
            "provider": "",
            "model": "",
            "generated_at": "",
            "from_cache": False,
            "primary_action": None,
            "ai_coverage": {
                "status": "unavailable",
                "holding_count": len(holds),
                "covered_count": 0,
                "uncovered_count": len(holds),
                "uncovered_codes": sorted(h["code"] for h in holds if h.get("code")),
            },
        }
    )
    return result


def _known_fund_index(fact_pack):
    known = {}
    for h in (fact_pack.get("portfolio") or {}).get("holdings") or []:
        code = str(h.get("code") or "").strip()
        if code:
            known[code] = {
                "name": h.get("name") or code,
                "value": _to_float(h.get("market_value")),
                "profit_pct": _to_float(h.get("profit_pct")),
                "metrics": h.get("core_stats") or h.get("reference_metrics"),
                "sources": ["持仓"],
                "role": "holding",
            }
    for c in fact_pack.get("candidates") or []:
        code = str(c.get("code") or "").strip()
        if code and code not in known:
            known[code] = {
                "name": c.get("name") or code,
                "value": 0.0,
                "profit_pct": 0.0,
                "metrics": c.get("core_stats") or c.get("reference_metrics"),
                "sources": list(c.get("sources") or ["观察列表"]),
                "role": "candidate",
            }
    return known


def _materialize_action(raw, known, invest_amount, data_quality, force_kind=None):
    raw = raw or {}
    code = str(raw.get("code") or "").strip()
    if not code or code not in known:
        return None
    meta = known[code]
    kind = force_kind or str(raw.get("kind") or "").strip()
    if kind not in KIND_META:
        return None
    if meta["role"] == "candidate" and kind in _SELL_KINDS | {"dca", "add"}:
        # Candidates cannot be sold/added/dca'd as holdings.
        if kind != "buy_new":
            kind = "watch_candidate"
    if meta["role"] == "holding" and kind == "buy_new":
        kind = "add"

    amount = raw.get("amount")
    try:
        amount = float(amount) if amount is not None and str(amount).strip() != "" else None
    except (TypeError, ValueError):
        amount = None

    value = meta["value"]
    if kind in _SELL_KINDS and amount is not None:
        amount = max(0.0, min(amount, value)) if value > 0 else max(0.0, amount)
    if kind in _BUY_KINDS and amount is not None:
        # A model must not invent spendable cash.  Without a user-confirmed
        # budget, keep the action but require the UI to collect an amount.
        amount = max(0.0, min(amount, invest_amount)) if invest_amount > 0 else None

    headline = str(raw.get("headline") or "").strip() or (KIND_META[kind]["label"] + "（AI）")
    reason = str(raw.get("reason") or "").strip()
    if reason and not reason.startswith("[AI"):
        reason = "[AI 决策大脑] " + reason
    elif not reason:
        reason = "[AI 决策大脑] 基于事实包综合判断"

    return _action(
        kind,
        code,
        str(raw.get("name") or meta["name"] or code),
        value,
        _detail_from_metrics(meta.get("metrics") or meta),
        headline=headline,
        amount=amount,
        amount_text=str(raw.get("amount_text") or "").strip(),
        reason=reason,
        risk_note=str(raw.get("risk_note") or "").strip(),
        priority=str(raw.get("priority") or "medium"),
        sources=["AI决策大脑"] + list(meta.get("sources") or []),
        profit_pct=meta.get("profit_pct") or 0.0,
        confidence=_confidence_from_quality(
            data_quality,
            ["AI 决策大脑输出", "基金代码已在事实包中校验", "本地决策记忆已注入事实包"],
        ),
        decision_status="ai_decided",
        decision_source="ai",
        ai_coverage_status="covered",
    )


def _action(
    kind,
    code,
    name,
    value,
    detail,
    *,
    headline,
    amount=None,
    amount_text="",
    reason="",
    risk_note="",
    priority="low",
    sources=None,
    profit_pct=0.0,
    confidence=None,
    decision_status="",
    decision_source="",
    ai_coverage_status="",
):
    meta = KIND_META[kind]
    priority = priority if priority in ("high", "medium", "low") else "low"
    return {
        "kind": kind,
        "kind_label": meta["label"],
        "icon": meta["icon"],
        "code": code,
        "name": name,
        "value": round(_to_float(value), 2),
        "profit_pct": round(_to_float(profit_pct), 2),
        "detail": detail or "",
        "headline": headline,
        "amount": round(amount, 2) if amount is not None else None,
        "amount_text": amount_text,
        "reason": reason,
        "risk_note": risk_note,
        "priority": priority,
        "sources": sources or [],
        "confidence": confidence or _confidence("low", ["未提供可信度信息"]),
        "decision_status": decision_status or "unknown",
        "decision_source": decision_source or "unknown",
        "ai_coverage_status": ai_coverage_status or "unknown",
    }


def _detail_from_metrics(metrics):
    """UI helper: NAV stats only — never local score/grade/tech labels."""
    metrics = metrics or {}
    if metrics.get("core_stats") or metrics.get("reference_metrics"):
        flat = {**(metrics.get("reference_metrics") or {}), **(metrics.get("core_stats") or {})}
    else:
        flat = metrics
    parts = []
    if flat.get("annual_return") is not None:
        parts.append("年化 " + str(round(_to_float(flat["annual_return"]) * 100, 1)) + "%")
    if flat.get("max_drawdown") is not None:
        parts.append("回撤 " + str(round(abs(_to_float(flat["max_drawdown"])) * 100, 1)) + "%")
    if flat.get("sharpe") is not None:
        parts.append("夏普 " + str(round(_to_float(flat["sharpe"]), 2)))
    if flat.get("return_20d") is not None:
        parts.append("近20日 " + str(round(_to_float(flat["return_20d"]) * 100, 1)) + "%")
    if flat.get("from_high_pct") is not None:
        parts.append("距高点 " + str(round(_to_float(flat["from_high_pct"]), 1)) + "%")
    return " · ".join(parts)


def _confidence(level, reasons):
    labels = {"high": "高可信", "medium": "中可信", "low": "低可信"}
    level = level if level in labels else "low"
    return {
        "level": level,
        "label": labels[level],
        "reasons": [str(r) for r in (reasons or []) if r],
    }


def _confidence_from_quality(data_quality, extra_reasons=None):
    quality = data_quality if isinstance(data_quality, dict) else {}
    level = str(quality.get("level") or "medium").lower()
    if level not in ("high", "medium", "low"):
        level = "medium"
    reasons = list(extra_reasons or [])
    if quality.get("summary"):
        reasons.append(str(quality.get("summary")))
    elif quality.get("label"):
        reasons.append(str(quality.get("label")))
    return _confidence(level, reasons or ["事实包已生成"])


def _market_snapshot(market):
    if not market:
        return None
    pe = _to_float(market.get("valuation_percentile"))
    senti = _to_float(market.get("sentiment_score"))
    return {
        "sentiment_score": senti,
        "sentiment_level": market.get("sentiment_level", ""),
        "valuation_percentile": pe,
        "valuation_level": market.get("valuation_level", ""),
        # Numeric helper only for UI metrics; not used as a local buy gate.
        "overheated": pe >= 70 or senti >= 70,
        "note": "市场情绪与价格分位为客观读数；是否追高由 AI 决策大脑判断。",
    }


def _default_headline(counts, advice_style, needs_amount):
    total = counts["sell"] + counts["add"] + counts["dca"] + counts["buy"] + counts.get("watch", 0)
    pending = counts.get("pending", 0)
    if total == 0:
        if pending:
            decided_hold = f"AI 已明确持有 {counts['hold']} 只；" if counts.get("hold") else ""
            return (
                f"{decided_hold}本次 AI 响应未覆盖 {pending} 只持仓，待 AI 判断；"
                f"本地未生成缺失持仓的投资结论。建议风格：{advice_style}。"
            )
        return f"AI 判断今日无需额外操作，保持持有（{counts['hold']} 只）。建议风格：{advice_style}。"
    parts = []
    if counts["sell"]:
        parts.append(f"止盈/止损 {counts['sell']}")
    if counts["add"]:
        parts.append(f"加仓 {counts['add']}")
    if counts["dca"]:
        parts.append(f"定投 {counts['dca']}")
    if counts["buy"]:
        parts.append(f"候选买入 {counts['buy']}")
    if counts.get("watch"):
        parts.append(f"观察候选 {counts['watch']}")
    extra = "；填入可投金额可完善买入数额" if needs_amount else ""
    hold_text = f"；AI 明确持有 {counts['hold']} 只" if counts.get("hold") else ""
    pending_text = f"；另有 {pending} 只持仓未覆盖，待 AI 判断" if pending else ""
    return f"AI 今日 {total} 项待处理：{'、'.join(parts)}{hold_text}{pending_text}{extra}。建议风格：{advice_style}。"


def _ai_decision_enabled(ai_config):
    cfg = ai_config or {}
    provider = str(cfg.get("provider") or "local").strip()
    return bool(cfg.get("remote_enabled")) and provider != "local"


def _priority_rank(priority):
    return {"high": 0, "medium": 1, "low": 2}.get(priority, 1)


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)
