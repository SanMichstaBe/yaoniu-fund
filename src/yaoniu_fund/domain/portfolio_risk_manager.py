"""Portfolio concentration and correlation facts without trade advice."""

import math

import pandas as pd


class PortfolioRiskManager:
    """评估候选基金放入当前组合后的风险。"""

    def __init__(self, fund_analyzer=None):
        self.fund_analyzer = fund_analyzer

    def evaluate(self, fund_code, fund_name, portfolio_value, candidate_analysis=None, planned_amount=0):
        holdings = portfolio_value.get("holdings", []) if portfolio_value else []
        total_value = float(portfolio_value.get("total_value", 0) or 0) if portfolio_value else 0

        if not holdings or total_value <= 0:
            return {
                "level": "low",
                "action": "集中度事实：暂无持仓",
                "max_single_pct": 0,
                "same_category_pct": 0,
                "max_correlation": None,
                "position_limit_pct": self._position_limit(candidate_analysis),
                "reasons": ["暂无持仓，组合相关性和集中度风险较低。"],
            }

        planned_amount = max(0, float(planned_amount or 0))
        projected_total = total_value + planned_amount
        category = self._classify(fund_name)
        same_code_amount = sum(float(h.get("amount", 0) or 0) for h in holdings if h.get("code") == fund_code)
        same_category_amount = sum(
            float(h.get("amount", 0) or 0)
            for h in holdings
            if self._classify(h.get("name", "")) == category
        )

        candidate_amount = same_code_amount + planned_amount
        single_pct = candidate_amount / projected_total * 100 if projected_total > 0 else 0
        same_category_pct = (same_category_amount + planned_amount) / projected_total * 100 if projected_total > 0 else 0
        max_correlation = self._max_correlation(fund_code, holdings)
        position_limit_pct = self._position_limit(candidate_analysis)

        reasons = []
        level = "low"

        if single_pct > position_limit_pct:
            level = "high"
            reasons.append(f"单只基金预计占比 {single_pct:.1f}%，超过 {position_limit_pct:.0f}% 风险上限。")
        elif single_pct > position_limit_pct * 0.8:
            level = self._max_level(level, "medium")
            reasons.append(f"单只基金预计占比 {single_pct:.1f}%，接近仓位上限。")

        if same_category_pct >= 45:
            level = "high"
            reasons.append(f"{category} 类资产预计占比 {same_category_pct:.1f}%，组合暴露偏集中。")
        elif same_category_pct >= 35:
            level = self._max_level(level, "medium")
            reasons.append(f"{category} 类资产预计占比 {same_category_pct:.1f}%，需要控制新增仓位。")

        if max_correlation is not None:
            if max_correlation >= 0.90:
                level = "high"
                reasons.append(f"与现有持仓最高相关性 {max_correlation:.2f}，分散效果有限。")
            elif max_correlation >= 0.75:
                level = self._max_level(level, "medium")
                reasons.append(f"与现有持仓最高相关性 {max_correlation:.2f}，存在同涨同跌风险。")

        if not reasons:
            reasons.append("组合集中度和相关性暂未触发明显风险限制。")

        if level == "high":
            action = "集中度事实：高风险区间"
        elif level == "medium":
            action = "集中度事实：中等风险区间"
        else:
            action = "集中度事实：未触发明显限制"

        return {
            "level": level,
            "action": action,
            "category": category,
            "max_single_pct": round(single_pct, 1),
            "same_category_pct": round(same_category_pct, 1),
            "max_correlation": round(max_correlation, 3) if max_correlation is not None else None,
            "position_limit_pct": position_limit_pct,
            "reasons": reasons,
        }

    def _position_limit(self, candidate_analysis):
        # User/global cap only — no local vol/drawdown scoring for limits.
        try:
            from yaoniu_fund.domain.risk_budget import RiskBudgetManager
            return float(RiskBudgetManager().single_fund_cap())
        except Exception:
            return 25.0

    def _max_correlation(self, fund_code, holdings):
        analyzer = self._get_fund_analyzer()
        if analyzer is None:
            return None
        target_returns = self._returns(analyzer.get_nav(fund_code))
        if target_returns.empty:
            return None

        correlations = []
        for holding in holdings:
            code = holding.get("code")
            if not code or code == fund_code:
                continue
            holding_returns = self._returns(analyzer.get_nav(code))
            aligned = pd.concat([target_returns, holding_returns], axis=1, join="inner").dropna()
            if len(aligned) < 3:
                continue
            corr = aligned.iloc[:, 0].corr(aligned.iloc[:, 1])
            if corr is not None and not math.isnan(corr):
                correlations.append(float(corr))
        if not correlations:
            return None
        return max(correlations)

    def _get_fund_analyzer(self):
        if self.fund_analyzer is not None:
            return self.fund_analyzer
        try:
            from yaoniu_fund.domain.analysis.fund_analyzer import FundAnalyzer
            self.fund_analyzer = FundAnalyzer()
            return self.fund_analyzer
        except Exception:
            return None

    @staticmethod
    def _returns(nav):
        if nav is None:
            return pd.Series(dtype=float)
        series = pd.Series(nav, dtype=float).dropna()
        if len(series) < 3:
            return pd.Series(dtype=float)
        return series.pct_change().dropna().reset_index(drop=True)

    @staticmethod
    def _classify(name):
        """行业主题分类器（8类：债券/现金/海外/科技/消费/医药/新能源/宽基指数/其他）。

        用于组合风险的"行业主题集中度"维度——粒度细，对齐同涨同跌/相关性判断。
        与 portfolio_rebalancer.classify_fund 是两套**有意分工**的分类器：
        本函数管"行业主题"（集中度/相关性/风险预算 theme 维度），
        classify_fund 管"配置大类"（再平衡/资金配置，5类粗粒度）。
        两者类别名和粒度不同是设计意图，不要强行合并。
        """
        name = str(name or "")
        if any(word in name for word in ["债", "货币", "现金"]):
            return "债券/现金"
        if any(word in name for word in ["纳", "QDII", "全球", "美国", "海外", "标普", "道琼"]):
            return "海外"
        if any(word in name for word in ["科技", "AI", "人工智能", "半导体", "芯片", "CPO", "通信", "机器人"]):
            return "科技"
        if any(word in name for word in ["消费", "白酒", "食品"]):
            return "消费"
        if any(word in name for word in ["医药", "医疗", "创新药"]):
            return "医药"
        if "新能源" in name or "光伏" in name or "电池" in name:
            return "新能源"
        if any(word in name for word in ["沪深", "中证", "上证", "创业板", "宽基", "A500"]):
            return "宽基指数"
        return "其他"

    @staticmethod
    def _max_level(left, right):
        order = {"low": 0, "medium": 1, "high": 2}
        return left if order[left] >= order[right] else right
