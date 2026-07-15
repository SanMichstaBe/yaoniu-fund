"""
Local fact pack builder — ledger + raw NAV stats only.

No local investment algorithms:
- no composite score / grade / tech_signal / entry_score / scan_score
- no multi-signal "final action"
- remote AI is the only decision brain
"""

from datetime import date, datetime

FACT_PACK_MODE = "facts_only"

DATA_SCOPE = (
    "事实包含：①持仓账本（净值多为 T+1 已公布）②净值路径统计 ③用户纪律线 ④近期操作记忆 "
    "⑤盘中会话 session（交易时钟 + 按暴露映射的相关指数/ETF 代理 + 美股隔夜，非基金实时净值）"
    "⑥公开重仓暴露 exposure（前几大持仓/行业占比/报告期/stale，季报滞后非实时仓位）"
    "⑦可选市场读数/资金流/命中重仓或主题的新闻。不含本地综合评分/多信号买卖结论。"
    "最终动作仅由远程 AI 给出。"
)

WEIGHTING_GUIDE = {
    "mode": FACT_PACK_MODE,
    "primary": (
        "ledger + path_summary + core_stats + memory + session.clock + "
        "session related proxies + exposure (holdings/industries)"
    ),
    "secondary": "market numbers, fund flow headline, news titles hit holdings/themes",
    "excluded": (
        "composite_score, grade, tech_signal, entry_score, scan_score, "
        "multi-signal actions, fake realtime fund NAV, full stock-level intraday quotes"
    ),
    "theme_priority": "prefer exposure.theme_hints / top_industries / top_holdings over broad indices",
}


def build_daily_fact_pack(
    portfolio_value,
    snapshots=None,
    advice_style="平衡",
    risk_manager=None,
    watch_candidates=None,
    new_candidates=None,
    invest_amount=0.0,
    sell_config=None,
    analyze_fn=None,
    market=None,
    budget_breaches=None,
    advisor_context=None,
    top_candidates=12,
    memory_limit=24,
    mode=None,
):
    """Assemble fact-only payload for remote AI daily decision."""
    # mode kept for API compat; always facts_only
    mode = FACT_PACK_MODE

    portfolio_value = portfolio_value or {}
    holdings = list(portfolio_value.get("holdings") or [])
    total = _to_float(portfolio_value.get("total_value"))
    invest_amount = max(_to_float(invest_amount), 0.0)
    held_codes = {str(h.get("code", "")).strip() for h in holdings if str(h.get("code", "")).strip()}

    analysis_by_code = {}
    if analyze_fn:
        for code in held_codes:
            analysis_by_code[code] = _safe_analyze(analyze_fn, code)

    holding_facts = [
        _holding_fact(
            h,
            analysis_by_code.get(str(h.get("code", "")).strip()),
            snapshots,
            sell_config,
            total,
        )
        for h in holdings
    ]

    candidates = _merge_candidates(watch_candidates, new_candidates, held_codes)
    candidate_facts = []
    for cand in candidates[: max(0, int(top_candidates))]:
        code = str(cand.get("code", "")).strip()
        analysis = _safe_analyze(analyze_fn, code) if analyze_fn and code else None
        candidate_facts.append(_candidate_fact(cand, analysis))

    breaches = []
    for item in budget_breaches or []:
        if not isinstance(item, dict):
            continue
        breaches.append(
            {
                "fund_code": str(item.get("fund_code") or "").strip(),
                "dimension": str(item.get("dimension") or "").strip(),
                "current_pct": _to_float(item.get("current_pct")),
                "limit_pct": _to_float(item.get("limit_pct")),
                "label": str(item.get("label") or item.get("name") or "").strip(),
            }
        )

    memory = _as_dict((advisor_context or {}).get("decision_memory"))
    if not memory:
        memory = build_decision_memory(limit=memory_limit, fund_codes=held_codes)

    guide = dict(WEIGHTING_GUIDE)
    # Rebuild related set from exposure-enriched facts (not fund-name only).
    # Reuse prior session proxies when related codes unchanged to avoid double fetch.
    session = _build_session_for_pack(
        holding_facts=holding_facts,
        holdings=holdings,
        candidate_facts=candidate_facts,
        watch_candidates=watch_candidates,
        new_candidates=new_candidates,
        advisor_context=advisor_context,
    )

    pack = {
        "as_of": date.today().isoformat(),
        "mode": mode,
        "advice_style": str(advice_style or "平衡"),
        "invest_amount": round(invest_amount, 2),
        "weighting_guide": guide,
        "portfolio": {
            "total_value": round(total, 2),
            "holding_count": len(holding_facts),
            "holdings": holding_facts,
        },
        "candidates": candidate_facts,
        "market": _market_facts(market),
        "session": session,
        "budget_breaches": breaches[:20],
        "memory": memory,
        "data_quality": _as_dict((advisor_context or {}).get("data_quality")),
        "context": _context_facts(advisor_context, rich=True),
        "data_scope": DATA_SCOPE,
        "nav_freshness": _nav_freshness(holdings),
        "instruction": (
            "facts_only 模式：无本地综合评分/多信号买卖结论。"
            "你是唯一决策大脑。"
            "【净值】holdings/core_stats 为已公布净值（常 T+1），禁止当作今日已成交价或实时净值。"
            "【暴露】theme/行业判断优先看 exposure（top_holdings/top_industries/theme_hints）；"
            "exposure.stale=true 表示季报偏旧，勿当作今日精确仓位。"
            "【盘中】session 含交易时钟与按暴露映射的相关指数/ETF/美股代理；用于判断今天 15:00 前动不动。"
            "宽基指数只作背景；主题节奏优先看 related_set 中的主题 ETF 与 exposure。"
            "session.clock.can_target_today_nav=true 时：下单通常对应当日收盘后才确认的净值（未知）。"
            "若 phase 为 after_close/holiday：不要怂恿「补今天的盘」，侧重复盘与下一交易日计划。"
            "优先：账本纪律 + exposure + session 盘中代理 + memory；次要：market/context 中命中重仓/主题的新闻资金流。"
            "memory 须阅读并尊重用户跳过/不同意。"
            "禁止臆造评分、未提供的净值点或新闻；无个股实时行情时不要编造重仓股分时。"
        ),
    }
    return pack


def build_fund_fact_signals(
    analysis, market=None, holding_context=None, advice_style="平衡", advisor_context=None, mode=None
):
    """Objective stats for a single-fund AI verdict — no local algorithms."""
    analysis = analysis if isinstance(analysis, dict) else {}
    market = market if isinstance(market, dict) else {}
    holding_context = holding_context if isinstance(holding_context, dict) else {}
    code = str(analysis.get("code") or holding_context.get("code") or "").strip()

    core = _core_stats(analysis)
    memory = _as_dict((advisor_context or {}).get("decision_memory"))
    if not memory and code:
        memory = build_decision_memory(limit=16, fund_codes={code})

    signals = {
        "fund_name": analysis.get("name") or holding_context.get("name") or "",
        "fund_code": code,
        "mode": FACT_PACK_MODE,
        "advice_style": advice_style,
        "core_stats": core or None,
        "path_summary": analysis.get("path_summary"),
        "exposure": compact_exposure(analysis.get("holdings_analysis")),
        "reference_metrics": core or None,
        "market": {
            "valuation_percentile": _num(market.get("valuation_percentile"), None),
            "sentiment_score": _num(market.get("sentiment_score"), None),
        },
        "holding": _holding_context_facts(holding_context) or None,
        "memory": memory or None,
        "weighting_guide": WEIGHTING_GUIDE,
        "data_scope": DATA_SCOPE,
    }
    metrics = core or {}
    signals.update(
        {
            "annual_return": metrics.get("annual_return"),
            "max_drawdown": metrics.get("max_drawdown"),
            "sharpe": metrics.get("sharpe"),
            "market_valuation": _num(market.get("valuation_percentile"), 50),
            "market_sentiment": _num(market.get("sentiment_score"), 50),
        }
    )
    for key in (
        "market_attribution",
        "valuation_heat",
        "news_attribution",
        "sector_momentum",
        "valuation_trend",
        "us_market",
        "analysis_history",
        "decision_history",
        "data_quality",
        "fund_flow",
    ):
        if key in (advisor_context or {}):
            signals[key] = (advisor_context or {}).get(key)
    return {k: v for k, v in signals.items() if v is not None}


def build_decision_memory(limit=24, fund_codes=None, history_path=None, plans_path=None):
    """Inject recent user/AI plan memory so remote AI is not amnesiac.

    history_path / plans_path are optional (tests / alternate storage).
    """
    fund_codes = {str(c).strip() for c in (fund_codes or set()) if str(c).strip()}
    limit = max(1, min(int(limit or 24), 60))

    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager

    hist_kwargs = {"path": history_path} if history_path else {}
    plan_kwargs = {"path": plans_path} if plans_path else {}
    history = DecisionActionHistoryManager(**hist_kwargs).list_records() or []
    plans = DecisionPlanManager(**plan_kwargs).list_plans() or []

    recent_actions = []
    skipped = set()
    for record in history:
        if not isinstance(record, dict):
            continue
        code = str(record.get("fund_code") or "").strip()
        if fund_codes and code and code not in fund_codes:
            continue
        action = str(record.get("user_action") or "").strip()
        recent_actions.append(
            {
                "date": str(record.get("created_at") or "")[:10],
                "code": code,
                "name": str(record.get("fund_name") or "")[:40],
                "ai_kind": str(record.get("advisor_kind") or record.get("advisor_kind_label") or "")[:30],
                "user_action": action,
                "user_action_label": str(record.get("user_action_label") or "")[:20],
                "note": str(record.get("user_note") or "")[:80],
            }
        )
        if action in ("skipped", "disagreed", "ignored") and code:
            skipped.add(code)
        if len(recent_actions) >= limit:
            break

    open_plans = []
    for plan in plans:
        if not isinstance(plan, dict):
            continue
        status = str(plan.get("status") or "").lower()
        if status and status not in ("active", "open", "watching", ""):
            continue
        code = str(plan.get("fund_code") or plan.get("code") or "").strip()
        if fund_codes and code and code not in fund_codes:
            continue
        open_plans.append(
            {
                "code": code,
                "name": str(plan.get("fund_name") or plan.get("name") or "")[:40],
                "plan_type": str(plan.get("plan_type") or "")[:20],
                "decision_label": str(plan.get("decision_label") or "")[:40],
                "summary": str(plan.get("summary") or "")[:100],
                "status": status or "active",
            }
        )
        if len(open_plans) >= min(12, limit):
            break

    return {
        "recent_user_actions": recent_actions,
        "open_plans": open_plans,
        "active_plans": open_plans,  # alias for older callers
        "recently_skipped_or_disagreed_codes": sorted(skipped)[:40],
        "note": "memory is user/AI plan history injected locally; respect skips/disagreements",
    }


def _holding_fact(holding, analysis, snapshots, sell_config, total_value):
    code = str(holding.get("code", "")).strip()
    value = _to_float(holding.get("amount"))
    profit_pct = _to_float(holding.get("profit_pct"))
    weight = _to_float(holding.get("portfolio_weight_pct"))
    if weight <= 0 and total_value > 0 and value > 0:
        weight = value / total_value * 100
    dca = holding.get("dca_plan") or {}
    peak = _peak_profit(code, snapshots, profit_pct)
    tp, sl, dd_line = _discipline_lines(sell_config)
    core = _core_stats(analysis) if _analysis_ok(analysis) else None

    fact = {
        "code": code,
        "name": holding.get("name") or code,
        "market_value": round(value, 2),
        "cost": round(_to_float(holding.get("cost")), 2),
        "profit_pct": round(profit_pct, 2),
        "weight_pct": round(weight, 2),
        "nav_date": str(holding.get("nav_date") or "")[:10],
        "latest_nav": _num((analysis or {}).get("latest_nav"), None) if analysis else None,
        "dca_plan": {
            "enabled": bool(dca.get("enabled")),
            "amount": round(_to_float(dca.get("amount")), 2),
            "frequency": dca.get("frequency") or "",
        }
        if dca
        else None,
        "discipline_lines": {
            "user_take_profit_pct": tp,
            "user_stop_loss_pct": sl,
            "user_profit_drawdown_pp": dd_line,
            "peak_profit_pct": round(peak, 2),
            "drawdown_from_peak_pp": round(max(0.0, peak - profit_pct), 2) if peak is not None else None,
            "profit_vs_take_profit_pp": round(profit_pct - tp, 2),
            "profit_vs_stop_loss_pp": round(profit_pct - sl, 2),
        },
        "core_stats": core,
        "path_summary": (analysis or {}).get("path_summary") if _analysis_ok(analysis) else None,
        "exposure": compact_exposure((analysis or {}).get("holdings_analysis")) if _analysis_ok(analysis) else None,
        "reference_metrics": core,
        "analysis_error": (analysis or {}).get("_analysis_error") if analysis else None,
    }
    return {k: v for k, v in fact.items() if v is not None}


def _candidate_fact(cand, analysis):
    code = str(cand.get("code", "")).strip()
    core = _core_stats(analysis) if _analysis_ok(analysis) else None
    fact = {
        "code": code,
        "name": cand.get("name") or code,
        "sources": list(cand.get("sources") or ["观察列表"]),
        "note": _strip_recommendation_text(
            cand.get("reason") or cand.get("message") or cand.get("recommendation") or ""
        ),
        "core_stats": core,
        "path_summary": (analysis or {}).get("path_summary") if _analysis_ok(analysis) else None,
        "exposure": compact_exposure((analysis or {}).get("holdings_analysis")) if _analysis_ok(analysis) else None,
        "reference_metrics": core,
        "analysis_error": (analysis or {}).get("_analysis_error") if analysis else None,
    }
    return {k: v for k, v in fact.items() if v is not None}


def _core_stats(analysis):
    """Standard NAV statistics only — not composite scores or trade labels."""
    if not _analysis_ok(analysis):
        return None
    risk = analysis.get("risk_analysis") or {}
    drawdown = analysis.get("drawdown_analysis") or {}
    tech_detail = analysis.get("tech_detail") or {}
    path = analysis.get("path_summary") or {}

    core = {
        "annual_return": _num(analysis.get("annual_return"), None),
        "annual_return_1y": _num(analysis.get("annual_return_1y"), None),
        "annual_return_3y": _num(analysis.get("annual_return_3y"), None),
        "max_drawdown": _num(analysis.get("max_drawdown"), None),
        "sharpe": _num(analysis.get("sharpe"), None),
        "sortino": _num(analysis.get("sortino"), None),
        "calmar": _num(analysis.get("calmar"), None),
        "win_rate": _num(analysis.get("win_rate"), None),
        "volatility": _num(
            risk.get("volatility") or risk.get("annual_volatility") or analysis.get("annual_vol"),
            None,
        ),
        "latest_nav": _num(analysis.get("latest_nav"), None),
        "return_5d": _num(path.get("return_5d"), None),
        "return_20d": _num(path.get("return_20d"), None),
        "return_60d": _num(path.get("return_60d"), None),
        "return_120d": _num(path.get("return_120d"), None),
        "return_252d": _num(path.get("return_252d"), None),
        "from_high_pct": _num(path.get("from_high_pct"), None),
        "obs_days": path.get("obs_days"),
        "momentum_1m": _num(tech_detail.get("momentum_1m"), None),
        "momentum_3m": _num(tech_detail.get("momentum_3m"), None),
        "rsi": _num(tech_detail.get("rsi"), None),
        "bb_position": _num(tech_detail.get("bb_position"), None),
        "current_drawdown": _num(drawdown.get("current_drawdown") or drawdown.get("drawdown"), None),
        "days_in_drawdown": drawdown.get("days_in_drawdown"),
    }
    return {k: v for k, v in core.items() if v is not None} or None


# Backward-compat name used by older callers/tests


def compact_exposure(holdings_analysis):
    """Public holdings exposure strip for AI — not a local buy/sell signal.

    Includes top holdings, coarse industries, report period, stale flag, theme hints.
    Source is quarterly disclosure (often lagging); never claim realtime positions.
    """
    if not isinstance(holdings_analysis, dict) or not holdings_analysis:
        return None

    top = holdings_analysis.get("top5") or holdings_analysis.get("top10") or []
    rows = []
    for item in top[:5]:
        if not isinstance(item, dict):
            continue
        pct = item.get("pct")
        if pct is None:
            pct = item.get("weight") or item.get("ratio") or item.get("占比")
        try:
            pct = round(float(pct), 2) if pct is not None and str(pct).strip() != "" else None
        except (TypeError, ValueError):
            pct = None
        name = str(item.get("name") or "").strip()
        code = str(item.get("code") or "").strip()
        if not name and not code:
            continue
        row = {"name": name or None, "code": code or None}
        if pct is not None:
            row["pct"] = pct
            row["weight"] = pct  # alias for older prompt readers
        rows.append(row)

    industry_pct = holdings_analysis.get("industry_pct") or {}
    top_industries = []
    if isinstance(industry_pct, dict):
        ranked = sorted(
            ((str(k), _to_float(v)) for k, v in industry_pct.items()),
            key=lambda kv: kv[1],
            reverse=True,
        )
        for name, pct in ranked:
            if pct > 0:
                top_industries.append({"industry": name, "pct": round(pct, 2)})
            if len(top_industries) >= 3:
                break

    report_period = str(holdings_analysis.get("report_period") or "").strip()
    report_date = str(holdings_analysis.get("report_date") or "").strip()
    # None = unknown / unparseable; True/False only when date is parseable.
    stale = _is_report_stale(report_date)
    theme_hints = _theme_hints_from_exposure(rows, top_industries)

    if not rows and not top_industries:
        return None

    top10 = holdings_analysis.get("top10_pct")
    try:
        top10 = round(float(top10), 2) if top10 is not None and str(top10).strip() != "" else None
    except (TypeError, ValueError):
        top10 = None

    out = {
        "available": True,
        "top_holdings": rows,
        "top": rows,  # legacy key used by older lean readers
        "top_industries": top_industries,
        "top10_pct": top10,
        "concentration": holdings_analysis.get("concentration") or holdings_analysis.get("concentration_risk") or "",
        "report_period": report_period or None,
        "report_date": report_date or None,
        "stale": stale,
        "theme_hints": theme_hints or None,
        "note": ("公开季报重仓/行业粗分，非实时仓位；stale=true 勿当今日精确持仓；stale 缺失表示报告期未知。"),
    }
    return {k: v for k, v in out.items() if v is not None and v != "" and v != []}


def _theme_hints_from_exposure(top_holdings, top_industries):
    """Lightweight keyword theme tags for AI + session related-set (not a score)."""
    blob_parts = []
    for item in top_holdings or []:
        blob_parts.append(str(item.get("name") or ""))
        blob_parts.append(str(item.get("code") or ""))
    for item in top_industries or []:
        blob_parts.append(str(item.get("industry") or ""))
    blob = " ".join(blob_parts).upper()
    rules = [
        (
            "科技/半导体",
            [
                "科技",
                "半导体",
                "芯片",
                "电子",
                "通信",
                "光模块",
                "CPO",
                "软件",
                "计算机",
                "英伟达",
                "NVDA",
                "苹果",
                "AAPL",
                "中际旭创",
                "北方华创",
                "寒武纪",
                "海光",
            ],
        ),
        ("新能源", ["新能源", "光伏", "电池", "锂电", "储能", "宁德", "比亚迪"]),
        ("医药", ["医药", "医疗", "生物", "创新药"]),
        ("消费", ["消费", "白酒", "食品", "饮料", "家电"]),
        ("金融", ["金融", "银行", "证券", "保险"]),
        ("周期资源", ["有色", "煤炭", "钢铁", "化工", "原油", "能源", "石油"]),
        ("海外/QDII", ["QDII", "纳斯达克", "标普", "美股", "海外"]),
    ]
    hints = []
    for label, kws in rules:
        if any(k.upper() in blob for k in kws):
            hints.append(label)
    return hints[:4]


def _is_report_stale(report_date, days=120):
    """Return True/False when date parseable; None when missing/invalid (unknown)."""
    if not report_date:
        return None
    try:
        rd = datetime.strptime(str(report_date)[:10], "%Y-%m-%d")
    except Exception:
        return None
    return (datetime.now() - rd).days > int(days)


def _market_facts(market):
    if not market:
        return None
    return {
        "sentiment_score": _num(market.get("sentiment_score"), None),
        "sentiment_level": market.get("sentiment_level") or "",
        "valuation_percentile": _num(market.get("valuation_percentile"), None),
        "valuation_level": market.get("valuation_level") or "",
    }


def _context_facts(advisor_context, rich=True):
    ctx = {}
    if not advisor_context:
        return ctx

    title_limit = 160 if rich else 100
    news_n = 8 if rich else 3
    idx_n = 8 if rich else 4
    sector_n = 6 if rich else 3

    flow = advisor_context.get("fund_flow")
    if isinstance(flow, dict) and flow.get("headline"):
        ctx["fund_flow_headline"] = str(flow.get("headline"))[:240]
    elif isinstance(flow, str) and flow.strip():
        ctx["fund_flow_headline"] = flow.strip()[:240]

    heat = advisor_context.get("valuation_heat")
    if isinstance(heat, dict):
        ctx["valuation_heat"] = {
            "chase_risk": heat.get("chase_risk"),
            "heat_level": heat.get("heat_level"),
            "summary": str(heat.get("summary") or "")[:200],
        }

    # P2: only news that hits holdings / industries / themes (drop generic noise).
    news = advisor_context.get("news_attribution")
    if isinstance(news, dict) and news.get("available"):
        hit_items = _news_items_hit_only(news, limit=news_n, title_limit=title_limit)
        if hit_items:
            ctx["news"] = {
                "items": hit_items,
                "from_cache": bool(news.get("from_cache")),
                "filter": "holdings_or_theme_hit_only",
            }
        elif news.get("summary"):
            # Keep a short note when nothing high-relevance matched.
            ctx["news"] = {
                "items": [],
                "summary": str(news.get("summary") or "")[:160],
                "filter": "holdings_or_theme_hit_only",
                "note": "无高相关命中新闻；勿用泛市场新闻解释个基。",
            }

    attr = advisor_context.get("market_attribution")
    if isinstance(attr, dict):
        indices = []
        for item in (attr.get("relevant_indices") or [])[:idx_n]:
            if isinstance(item, dict):
                indices.append(
                    {
                        "name": item.get("name"),
                        "change_1d_pct": item.get("change_1d_pct"),
                        "change_5d_pct": item.get("change_5d_pct"),
                        "change_20d_pct": item.get("change_20d_pct"),
                    }
                )
        holding_attr = _compact_attr_exposure(attr.get("holding_attribution") or {})
        if indices or attr.get("summary") or holding_attr:
            block = {
                "summary": str(attr.get("summary") or "")[:200],
                "indices": indices,
                "themes": (attr.get("themes") or [])[:4],
            }
            if holding_attr:
                block["holding_attribution"] = holding_attr
                block["exposure"] = holding_attr
            ctx["market_attribution"] = block

    sectors = advisor_context.get("sector_momentum") or []
    if isinstance(sectors, list) and sectors:
        ctx["sector_momentum"] = sectors[:sector_n]

    return ctx


def _compact_attr_exposure(holding_attribution):
    """Slim holding_attribution / exposure for daily context (P0/P2)."""
    ha = holding_attribution or {}
    if not isinstance(ha, dict) or not ha:
        return None
    top_holdings = []
    for item in (ha.get("top_holdings") or [])[:5]:
        if not isinstance(item, dict):
            continue
        top_holdings.append(
            {
                "name": item.get("name"),
                "code": item.get("code"),
                "pct": item.get("pct") if item.get("pct") is not None else item.get("weight"),
            }
        )
    top_industries = []
    for item in (ha.get("top_industries") or [])[:3]:
        if isinstance(item, dict) and item.get("industry"):
            top_industries.append(
                {
                    "industry": item.get("industry"),
                    "pct": item.get("pct"),
                }
            )
    if not top_holdings and not top_industries and not ha.get("summary"):
        return None
    if "stale" in ha:
        stale_raw = ha.get("stale")
        stale_val = None if stale_raw is None else bool(stale_raw)
    elif ha.get("report_date"):
        stale_val = _is_report_stale(ha.get("report_date"))
    else:
        stale_val = None
    out = {
        "available": bool(ha.get("available", True)),
        "summary": str(ha.get("summary") or "")[:160],
        "top_holdings": top_holdings or None,
        "top_industries": top_industries or None,
        "top10_pct": ha.get("top10_pct"),
        "concentration": ha.get("concentration") or None,
        "report_period": ha.get("report_period") or None,
        "report_date": ha.get("report_date") or None,
        "stale": stale_val,
        "theme_hints": ha.get("theme_hints") or None,
        "note": "公开季报重仓线索；stale=true 勿当今日仓位；stale 缺失=报告期未知。",
    }
    return {k: v for k, v in out.items() if v is not None and v != "" and v != []}


def _news_items_hit_only(news, limit=6, title_limit=160):
    """Keep news that hit holdings/industries/themes; drop generic market noise.

    Match on reason tags only — do NOT use raw score thresholds (high score without
    命中* tags is still noise). Align with news_attribution reason strings:
    命中重仓股 / 命中重仓行业 / 命中基金主题.
    """
    items = []
    hit_markers = (
        "命中重仓",
        "命中行业",
        "命中基金主题",
        "命中主题",
        "重仓股",
        "重仓行业",
    )
    for item in news.get("items") or []:
        if not isinstance(item, dict):
            continue
        reasons = item.get("reasons") or []
        reason_text = " ".join(str(r) for r in reasons)
        if not any(key in reason_text for key in hit_markers):
            continue
        score = _to_float(item.get("score"))
        items.append(
            {
                "title": str(item.get("title") or "")[:title_limit],
                "direction": item.get("direction"),
                "source": str(item.get("source") or "")[:40],
                "reasons": [str(r)[:40] for r in reasons[:2]],
                "score": score if score else None,
            }
        )
        if len(items) >= limit:
            break
    return items


def _build_session_for_pack(
    holding_facts,
    holdings,
    candidate_facts,
    watch_candidates,
    new_candidates,
    advisor_context,
):
    """Exposure-aware session: remap related ETFs; reuse proxies if codes unchanged.

    Always refresh trading clock / as_of when reusing proxies — frozen clock would
    mis-state minutes_to_cutoff near 15:00. Do not reuse a failed empty a_share
    payload forever; allow a rebuild attempt.
    """
    prior = _as_dict((advisor_context or {}).get("session"))
    force = bool((advisor_context or {}).get("session_force_refresh"))
    hold_src = holding_facts or holdings or []
    cand_src = candidate_facts or list(watch_candidates or []) + list(new_candidates or [])
    try:
        from yaoniu_fund.application.session_market import (
            _related_key,
            build_session_snapshot,
            resolve_related_set,
            trading_clock,
        )

        related = resolve_related_set(holdings=hold_src, watch_candidates=cand_src)
        prior_rs = prior.get("related_set") or {}
        prior_related = {
            "index_codes": list(prior_rs.get("indices") or []),
            "etf_codes": list(prior_rs.get("etfs") or []),
            "us_symbols": list(prior_rs.get("us") or []),
        }
        prior_a = prior.get("a_share")
        prior_a_ok = (
            isinstance(prior_a, dict)
            and prior_a.get("available") is not False
            and bool(prior_a.get("indices") or prior_a.get("etfs"))
        )
        same_codes = prior and prior_a_ok and not force and _related_key(related) == _related_key(prior_related)
        if same_codes:
            session = dict(prior)
            session["related_set"] = {
                "indices": related["index_codes"],
                "etfs": related["etf_codes"],
                "us": related["us_symbols"],
                "reasons": related["reasons"],
            }
            # Proxies can be cached; the decision clock must be current.
            now = datetime.now()
            session["clock"] = trading_clock(now)
            session["as_of"] = now.strftime("%Y-%m-%d %H:%M:%S")
            return session
        session = build_session_snapshot(
            holdings=hold_src,
            watch_candidates=cand_src,
            force_refresh=force,
        )
        return session
    except Exception as exc:
        if prior:
            # Still refresh clock on fallback so UI/AI see current phase.
            try:
                from yaoniu_fund.application.session_market import trading_clock

                prior = dict(prior)
                now = datetime.now()
                prior["clock"] = trading_clock(now)
                prior["as_of"] = now.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
            return prior
        return {
            "available": False,
            "error": str(exc)[:120],
            "limitations": ["盘中会话构建失败，仅账本可用。"],
        }


def _holding_context_facts(holding_context):
    """Accept flat holding dict or nested {holding: {...}} from advisor contexts."""
    h = holding_context or {}
    if not h:
        return None
    if not any(k in h for k in ("code", "name", "amount", "profit_pct")) and isinstance(h.get("holding"), dict):
        h = h.get("holding") or {}
    out = {}
    for key in ("code", "name", "amount", "cost", "profit", "profit_pct", "portfolio_weight_pct", "nav_date"):
        if key in h and h.get(key) is not None:
            out[key] = h.get(key)
    return out or None


def _merge_candidates(watch_candidates, new_candidates, held_codes):
    merged = []
    seen = set(held_codes or set())
    for src_name, bucket in (("观察列表", watch_candidates), ("候选", new_candidates)):
        for cand in bucket or []:
            if not isinstance(cand, dict):
                continue
            code = str(cand.get("code") or "").strip()
            if not code or code in seen:
                continue
            seen.add(code)
            row = dict(cand)
            sources = list(row.get("sources") or [])
            if src_name not in sources:
                sources.append(src_name)
            row["sources"] = sources
            # Never forward local recommendation / scoring fields
            for drop_key in (
                "action",
                "recommendation",
                "score",
                "ai_score",
                "entry_score",
                "scan_score",
                "tech_signal",
                "grade",
                "quality_score",
                "composite_score",
            ):
                row.pop(drop_key, None)
            merged.append(row)
    return merged


def _discipline_lines(sell_config):
    try:
        if sell_config is None:
            from yaoniu_fund.domain.sell_discipline import SellDisciplineConfig

            sell_config = SellDisciplineConfig()
        return (
            float(sell_config.take_profit_pct()),
            float(sell_config.stop_loss_pct()),
            float(sell_config.drawdown_pp()),
        )
    except Exception:
        return 30.0, -15.0, 10.0


def _peak_profit(code, snapshots, fallback):
    peak = None
    for snapshot in snapshots or []:
        for holding in snapshot.get("holdings", []) or []:
            if str(holding.get("code", "")).strip() != code:
                continue
            value = _to_float(holding.get("profit_pct"), None)
            if value is None:
                continue
            peak = value if peak is None else max(peak, value)
    if peak is None:
        return _to_float(fallback)
    return float(peak)


def _nav_freshness(holdings):
    dates = []
    for h in holdings or []:
        d = str(h.get("nav_date") or "")[:10]
        if d:
            dates.append(d)
    if not dates:
        return None
    oldest = min(dates)
    try:
        age = (date.today() - datetime.strptime(oldest, "%Y-%m-%d").date()).days
    except ValueError:
        return f"净值日期 {oldest}"
    if age <= 3:
        return f"净值较新（最旧 {age} 天前）"
    if age <= 10:
        return f"净值略旧：最旧 {age} 天前"
    return f"净值数据偏旧：最旧 {age} 天前（建议刷新）"


def _safe_analyze(analyze_fn, code):
    if not analyze_fn or not code:
        return None
    try:
        result = analyze_fn(code)
        if isinstance(result, dict):
            return _strip_action_language(result)
        return {"_analysis_error": "empty"}
    except Exception as exc:
        return {"_analysis_error": str(exc)[:120]}


def _analysis_ok(analysis):
    return isinstance(analysis, dict) and analysis and not analysis.get("_analysis_error")


def _strip_recommendation_text(text):
    text = str(text or "")
    banned = (
        "推荐买入",
        "强烈推荐",
        "强烈买入",
        "建议止损",
        "可以加仓",
        "建议加仓",
        "建议减仓",
        "建议卖出",
        "必须买",
        "必须卖",
        "适合定投",
        "优质买点",
        "较好买点",
        "可以关注",
        "暂不建议",
        "小额试仓",
    )
    for word in banned:
        text = text.replace(word, "")
    return text.strip()


def _strip_action_language(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in ("action", "recommendation", "portfolio_action", "final_decision", "decision"):
                continue
            if key in (
                "score",
                "grade",
                "tech_signal",
                "total_score",
                "final_score",
                "ai_score",
                "scan_score",
                "quality_score",
                "composite_score",
                "entry_score",
                "liquidity_score",
                "avg_stock_score",
            ):
                # Drop local algorithm labels/scores from anything sent via analyze_fn
                continue
            if key == "drawdown_analysis" and isinstance(item, dict):
                dd = dict(item)
                dd.pop("recommendation", None)
                dd.pop("entry_score", None)
                dd.pop("depth", None)  # often a local label like "深度回调"
                out[key] = _strip_action_language(dd)
                continue
            out[key] = _strip_action_language(item)
        return out
    if isinstance(value, list):
        return [_strip_action_language(item) for item in value]
    if isinstance(value, str):
        return _strip_recommendation_text(value)
    return value


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _to_float(value, default=0.0):
    try:
        if value is None:
            return float(default)
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _num(value, default=None):
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default
