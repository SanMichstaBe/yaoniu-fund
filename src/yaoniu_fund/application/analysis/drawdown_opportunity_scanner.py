"""
Find drawdown-based watch opportunities outside the user's added funds.
"""

DEFAULT_KEYWORD_GROUPS = {
    "科技成长": ["人工智能", "半导体", "算力", "芯片", "通信", "CPO", "云计算", "机器人", "科创"],
    "宽基指数": ["沪深300", "中证500", "创业板", "科创50", "中证1000", "中证2000", "宽基"],
    "新能源": ["新能源", "光伏", "锂电", "储能", "新能源汽车"],
    "医药健康": ["医药", "创新药", "医疗", "中药", "生物医药"],
    "消费": ["消费", "白酒", "食品", "家电", "农业"],
    "金融周期": ["银行", "证券", "保险", "有色", "煤炭", "黄金", "稀土"],
    "红利稳健": ["红利", "红利低波", "债券", "短债"],
    "海外QDII": ["纳斯达克", "标普", "港股科技", "QDII", "全球科技"],
}


DEFAULT_KEYWORDS = []
for _i in range(max(len(items) for items in DEFAULT_KEYWORD_GROUPS.values())):
    for _items in DEFAULT_KEYWORD_GROUPS.values():
        if _i < len(_items):
            DEFAULT_KEYWORDS.append(_items[_i])


class DrawdownOpportunityScanner:
    """Scan a bounded theme pool for funds that may be worth watching on drawdown."""

    def __init__(
        self,
        sector_scanner=None,
        portfolio_manager=None,
        valuation_tracker=None,
        keywords=None,
    ):
        self.sector_scanner = sector_scanner
        self.portfolio_manager = portfolio_manager
        self.valuation_tracker = valuation_tracker
        self.keywords = keywords or DEFAULT_KEYWORDS

    def scan(self, limit_per_keyword=8, max_results=5, max_keywords=None):
        scanner = self._get_sector_scanner()
        excluded_codes = self._excluded_codes()
        opportunities = []
        seen_codes = set()
        keywords = self.keywords[:max_keywords] if max_keywords else self.keywords

        for keyword in keywords:
            try:
                candidates = scanner.scan_by_keyword(keyword, limit=limit_per_keyword)
            except Exception:
                candidates = []

            for candidate in candidates or []:
                code = str(candidate.get("code", "")).strip()
                if not code or code in excluded_codes or code in seen_codes:
                    continue
                seen_codes.add(code)

                opportunity = self._build_opportunity(candidate, keyword)
                if opportunity:
                    opportunities.append(opportunity)

        opportunities.sort(key=_opportunity_sort_key, reverse=True)
        return opportunities[:max_results]

    def _get_sector_scanner(self):
        if self.sector_scanner is None:
            from yaoniu_fund.application.analysis.sector_scanner import SectorScanner

            self.sector_scanner = SectorScanner()
        return self.sector_scanner

    def _excluded_codes(self):
        codes = set()

        pm = self.portfolio_manager
        if pm is None:
            from yaoniu_fund.application.portfolio_manager import PortfolioManager

            pm = PortfolioManager()
            self.portfolio_manager = pm
        for holding in getattr(pm, "portfolio", []) or []:
            if str(holding.get("status") or "open") == "closed":
                continue
            code = str(holding.get("code", "")).strip()
            if code:
                codes.add(code)
        for order in getattr(pm, "pending_orders", []) or []:
            if str(order.get("status") or "pending") != "pending":
                continue
            code = str(order.get("code", "")).strip()
            if code:
                codes.add(code)

        tracker = self.valuation_tracker
        if tracker is None:
            from yaoniu_fund.application.valuation_tracker import ValuationTracker

            tracker = ValuationTracker()
            self.valuation_tracker = tracker
        watched = ((getattr(tracker, "data", {}) or {}).get("funds", {}) or {}).keys()
        for code in watched:
            code = str(code).strip()
            if code:
                codes.add(code)

        return codes

    def _build_opportunity(self, candidate, keyword):
        drawdown = candidate.get("drawdown_analysis") or {}
        current_drawdown = _num(drawdown.get("current_drawdown"), 0)
        entry_score = _num(drawdown.get("entry_score"), 0)
        score = _num(candidate.get("score"), 0)
        max_drawdown = abs(_num(candidate.get("max_drawdown"), 0))
        tech_signal = str(candidate.get("tech_signal", "")).lower()
        annual_return = _num(candidate.get("annual_return"), 0)
        sharpe = _num(candidate.get("sharpe"), 0)
        sentiment = candidate.get("sentiment_analysis") or {}
        momentum_20d = _num(candidate.get("momentum_20d"), _num(sentiment.get("momentum_20d"), 0))
        profile = _threshold_profile(keyword, candidate.get("name", ""))

        pullback_ready = (
            current_drawdown <= -profile["drawdown"]
            and entry_score >= profile["entry_score"]
            and score >= profile["score"]
        )
        strong_trend = (
            score >= 74
            and annual_return >= 0.08
            and sharpe >= 0.6
            and max_drawdown <= profile["max_drawdown"]
            and (tech_signal == "bullish" or momentum_20d >= 0.04)
            and current_drawdown <= -0.02
        )
        if not pullback_ready and not strong_trend:
            return None
        if max_drawdown > profile["max_drawdown"]:
            return None
        if tech_signal in ["bearish", "sell"] or "看空" in tech_signal or "偏弱" in tech_signal:
            return None

        code = str(candidate.get("code", "")).strip()
        name = candidate.get("name") or ("基金" + code)
        if pullback_ready:
            recommendation = drawdown.get("recommendation", "回调可关注")
            entry_type = "pullback"
        else:
            recommendation = "强趋势观察"
            entry_type = "trend"
        priority = "high" if current_drawdown <= -0.20 or entry_score >= 75 else "normal"

        return {
            "code": code,
            "name": name,
            "keyword": keyword,
            "entry_type": entry_type,
            "score": round(score, 1),
            "current_drawdown": round(current_drawdown, 4),
            "entry_score": round(entry_score, 1),
            "recommendation": recommendation,
            "priority": priority,
            "message": _build_message(name, current_drawdown, entry_score, score, recommendation),
        }


def _build_message(name, current_drawdown, entry_score, score, recommendation):
    return (
        "回撤事实候选："
        + str(name)
        + " 当前回撤 "
        + _percent(current_drawdown)
        + "，回调特征分 "
        + str(round(entry_score, 1))
        + "，综合评分 "
        + str(round(score, 1))
        + "，深度标签「"
        + str(recommendation)
        + "」。是否买入由远程 AI 判断，本条不是操作结论。"
    )


def _opportunity_sort_key(item):
    entry_type_bonus = 12 if item.get("entry_type") == "pullback" else 5
    return (
        entry_type_bonus,
        item["entry_score"],
        item["score"],
        abs(item["current_drawdown"]),
    )


def _threshold_profile(keyword, name=""):
    text = str(keyword or "") + " " + str(name or "")
    low_vol_terms = ["红利", "低波", "债", "短债", "货币", "银行"]
    high_vol_terms = [
        "人工智能",
        "算力",
        "半导体",
        "芯片",
        "CPO",
        "机器人",
        "科创",
        "新能源",
        "光伏",
        "锂电",
        "储能",
        "创新药",
        "港股科技",
        "有色",
        "煤炭",
        "黄金",
        "稀土",
    ]
    # Broad-market / passive index funds score systematically lower on quality metrics;
    # use a relaxed score gate so entry timing (entry_score) carries more weight.
    index_terms = [
        "沪深300",
        "中证500",
        "中证1000",
        "中证2000",
        "宽基",
        "科创50",
        "创业板",
        "纳斯达克",
        "标普",
        "QDII",
        "全球",
        "港股",
    ]
    if any(term in text for term in low_vol_terms):
        return {"drawdown": 0.03, "entry_score": 45, "score": 55, "max_drawdown": 0.40}
    if any(term in text for term in high_vol_terms):
        return {"drawdown": 0.08, "entry_score": 50, "score": 60, "max_drawdown": 0.65}
    if any(term in text for term in index_terms):
        return {"drawdown": 0.05, "entry_score": 45, "score": 48, "max_drawdown": 0.55}
    return {"drawdown": 0.05, "entry_score": 48, "score": 60, "max_drawdown": 0.55}


def _percent(value):
    return "{:.2%}".format(value)


def _num(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
