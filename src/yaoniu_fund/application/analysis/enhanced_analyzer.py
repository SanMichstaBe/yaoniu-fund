"""
增强版分析器
结合持仓、算法、市场环境综合分析
"""

from typing import Dict

from yaoniu_fund.application.portfolio_manager import PortfolioManager
from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer


class EnhancedAnalyzer:
    """增强版分析器"""

    def __init__(self):
        self.portfolio_manager = PortfolioManager()
        self.tech_analyzer = TechFundAnalyzer()

    def comprehensive_analysis(self, fund_code: str) -> Dict:
        """
        综合分析基金

        结合：
        1. 基金本身质量
        2. 用户持仓情况
        3. 市场环境
        4. 行业热度
        5. 价格分位水平
        6. 技术指标
        """
        # 1. 基金基础分析
        fund_analysis = self.tech_analyzer.analyze_tech_fund(fund_code)
        if not fund_analysis:
            return None

        # 2. 获取用户持仓信息
        user_holding = self.portfolio_manager.get_holding(fund_code)
        current_nav = self.portfolio_manager.get_current_nav(fund_code)

        # 3. 获取市场数据
        sentiment = self.tech_analyzer.get_market_sentiment()
        valuation = self.tech_analyzer.get_valuation_percentile()

        # 4. 获取技术指标
        tech_metrics = fund_analysis.get("tech_metrics", {})

        # 5. 综合评分
        final_score = self._calculate_final_score(
            fund_analysis, user_holding, sentiment, valuation, tech_metrics, current_nav
        )

        # 6. 生成智能推荐
        recommendation = self._generate_smart_recommendation(
            final_score, fund_analysis, user_holding, sentiment, valuation, tech_metrics
        )

        # 7. 组装完整分析结果
        result = {
            "fund_code": fund_code,
            "fund_score": fund_analysis.get("total_score", 0),
            "final_score": final_score,
            "grade": self._get_grade(final_score),
            "annual_return": fund_analysis.get("annual_return", 0),
            "annual_vol": fund_analysis.get("annual_vol", 0),
            "max_drawdown": fund_analysis.get("max_drawdown", 0),
            "sharpe": fund_analysis.get("sharpe", 0),
            "rsi": tech_metrics.get("rsi", 50),
            "momentum_20d": tech_metrics.get("momentum_20d", 0),
            "sentiment_score": sentiment.get("score", 50),
            "sentiment_level": sentiment.get("level", "N/A"),
            "valuation_percentile": valuation.get("pe_percentile", 50),
            "valuation_level": valuation.get("level", "N/A"),
            "user_holding": user_holding,
            "current_nav": current_nav,
            "recommendation": recommendation,
            "analysis_details": self._generate_analysis_details(
                fund_analysis, user_holding, sentiment, valuation, tech_metrics, final_score
            ),
        }

        return result

    def _calculate_final_score(self, fund_analysis, user_holding, sentiment, valuation, tech_metrics, current_nav=0):
        """计算最终综合评分"""
        score = 0

        # 基金质量 (40%)
        fund_score = fund_analysis.get("total_score", 50)
        score += fund_score * 0.4

        # 市场情绪 (15%)
        sentiment_score = sentiment.get("score", 50)
        # 恐慌时高分，贪婪时低分
        sentiment_adj = 100 - sentiment_score  # 反转
        score += sentiment_adj * 0.15

        # 价格分位水平 (15%)
        valuation_pct = valuation.get("pe_percentile", 50)
        # 价格分位低时高分，价格分位高时低分
        valuation_adj = 100 - valuation_pct  # 反转
        score += valuation_adj * 0.15

        # 动量指标 (15%)
        rsi = tech_metrics.get("rsi", 50)
        momentum = tech_metrics.get("momentum_20d", 0)

        # RSI评分（超卖加分，超买减分）
        if rsi < 30:
            rsi_score = 90
        elif rsi < 40:
            rsi_score = 75
        elif rsi < 60:
            rsi_score = 60
        elif rsi < 70:
            rsi_score = 45
        else:
            rsi_score = 30

        # 动量评分
        if momentum > 0.10:
            mom_score = 40
        elif momentum > 0.05:
            mom_score = 55
        elif momentum > 0:
            mom_score = 65
        elif momentum > -0.05:
            mom_score = 50
        else:
            mom_score = 35

        momentum_score = (rsi_score + mom_score) / 2
        score += momentum_score * 0.15

        # 持仓状态 (15%)
        if user_holding:
            profit_pct = self._calculate_holding_profit_pct(user_holding, current_nav)
            # 盈利时适当减分（避免追高），亏损时适当加分（可能补仓机会）
            if profit_pct > 30:
                holding_score = 40
            elif profit_pct > 10:
                holding_score = 55
            elif profit_pct > -10:
                holding_score = 65
            else:
                holding_score = 75
        else:
            holding_score = 60  # 新基金默认60分

        score += holding_score * 0.15

        return round(score, 1)

    def _calculate_holding_profit_pct(self, user_holding, current_nav):
        """按份额和当前单位净值计算持仓收益率。"""
        cost = user_holding.get("cost", 0)
        shares = user_holding.get("shares", 0)
        if cost <= 0:
            return 0
        if shares > 0 and current_nav > 0:
            current_value = shares * current_nav
            return (current_value - cost) / cost * 100
        return user_holding.get("profit_pct", 0)

    def _generate_smart_recommendation(
        self, final_score, fund_analysis, user_holding, sentiment, valuation, tech_metrics
    ):
        """Quality-band feature summary only — never a buy/sell recommendation.

        Kept under legacy key `recommendation` for API/storage compatibility.
        Remote AI is the sole decision brain for actions.
        """
        if final_score >= 85:
            action = "高分档（特征）"
            confidence = 0.9
        elif final_score >= 75:
            action = "中高分档（特征）"
            confidence = 0.8
        elif final_score >= 65:
            action = "中分档（特征）"
            confidence = 0.7
        elif final_score >= 55:
            action = "中低分档（特征）"
            confidence = 0.6
        else:
            action = "低分档（特征）"
            confidence = 0.5

        fund_score = fund_analysis.get("total_score", 0)
        annual_return = fund_analysis.get("annual_return", 0)
        max_dd = fund_analysis.get("max_drawdown", 0)
        reasons = [
            f"综合分 {final_score} / 基金分 {fund_score}",
            f"年化 {annual_return:.1%} / 最大回撤 {max_dd:.1%}",
            f"情绪 {sentiment.get('score', 50)} / 价格分位 {valuation.get('pe_percentile', 50)}%",
            f"RSI {tech_metrics.get('rsi', 50)}",
        ]
        if user_holding:
            current_nav = self.portfolio_manager.get_current_nav(user_holding["code"])
            profit_pct = self._calculate_holding_profit_pct(user_holding, current_nav)
            reasons.append(f"持仓收益 {profit_pct:.1f}%（事实）")
        else:
            reasons.append("当前未持仓（事实）")
        reasons.append("是否买卖由远程 AI 判断，本字段不是操作结论。")

        return {
            "action": action,
            "confidence": round(confidence, 2),
            "reasons": reasons,
        }

    def _generate_analysis_details(self, fund_analysis, user_holding, sentiment, valuation, tech_metrics, final_score):
        """生成详细分析报告"""
        details = []

        details.append(f"### 综合评分: {final_score}/100")
        details.append("")

        details.append("#### 1. 基金质量分析")
        details.append(f"- 评分: {fund_analysis.get('total_score', 0)}/100")
        details.append(f"- 年化收益: {fund_analysis.get('annual_return', 0):.2%}")
        details.append(f"- 最大回撤: {fund_analysis.get('max_drawdown', 0):.2%}")
        details.append(f"- 夏普比率: {fund_analysis.get('sharpe', 0):.2f}")
        details.append("")

        details.append("#### 2. 市场环境分析")
        details.append(f"- 短期情绪温度: {sentiment.get('score', 50)}/100 ({sentiment.get('level', 'N/A')})")
        details.append(f"- 价格分位: {valuation.get('pe_percentile', 50)}% ({valuation.get('level', 'N/A')})")
        details.append("")

        details.append("#### 3. 技术面分析")
        details.append(f"- RSI: {tech_metrics.get('rsi', 50):.1f}")
        details.append(f"- 20日动量: {tech_metrics.get('momentum_20d', 0):.2%}")
        details.append("")

        if user_holding:
            details.append("#### 4. 持仓分析")
            current_nav = self.portfolio_manager.get_current_nav(user_holding["code"])
            profit_pct = self._calculate_holding_profit_pct(user_holding, current_nav)
            details.append(f"- 持仓成本: {user_holding['cost']:.4f}")
            details.append(f"- 当前净值: {current_nav:.4f}")
            details.append(f"- 持仓收益: {profit_pct:.2f}%")
            details.append("")

        return "\n".join(details)

    def _get_grade(self, score):
        """获取等级"""
        if score >= 90:
            return "S"
        elif score >= 85:
            return "A+"
        elif score >= 80:
            return "A"
        elif score >= 75:
            return "A-"
        elif score >= 70:
            return "B+"
        elif score >= 65:
            return "B"
        elif score >= 60:
            return "B-"
        elif score >= 55:
            return "C+"
        elif score >= 50:
            return "C"
        else:
            return "D"

    def batch_analysis(self, fund_codes: list) -> list:
        """批量分析"""
        results = []
        for code in fund_codes:
            result = self.comprehensive_analysis(code)
            if result:
                results.append(result)
        return results

    def analyze_portfolio(self) -> dict:
        """分析整个持仓"""
        portfolio_value = self.portfolio_manager.calculate_portfolio_value()

        # 分析每只持仓
        holdings_analysis = []
        for h in portfolio_value["holdings"]:
            analysis = self.comprehensive_analysis(h["code"])
            if analysis:
                holdings_analysis.append({**h, "analysis": analysis})

        # 资产配置
        allocation = self.portfolio_manager.get_portfolio_allocation()

        return {"portfolio_value": portfolio_value, "holdings_analysis": holdings_analysis, "allocation": allocation}


def demo():
    """演示"""
    analyzer = EnhancedAnalyzer()

    print("=" * 70)
    print("增强版分析器演示")
    print("=" * 70)

    # 分析单只基金
    print("\n分析基金 159519:")
    result = analyzer.comprehensive_analysis("159519")
    if result:
        print(f"  综合评分: {result['final_score']}")
        print(f"  推荐: {result['recommendation']['action']}")
        print(f"  理由: {result['recommendation']['reasons']}")

    print("\n" + "=" * 70)


if __name__ == "__main__":
    demo()
