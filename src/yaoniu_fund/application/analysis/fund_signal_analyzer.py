"""
基金多信号分析器

把单一综合评分拆成类似 ai-hedge-fund 的多分析员信号：
signal + confidence + score + reasons。
"""

from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer


class FundSignalAnalyzer:
    """将已有基金分析结果包装成可解释的多信号结构。"""

    def __init__(self, fund_analyzer=None, market_analyzer=None):
        self.fund_analyzer = fund_analyzer
        self.market_analyzer = market_analyzer or TechFundAnalyzer()

    def analyze(self, fund_code):
        if self.fund_analyzer is None:
            from yaoniu_fund.domain.analysis.fund_analyzer import FundAnalyzer

            self.fund_analyzer = FundAnalyzer()
        result = self.fund_analyzer.analyze(fund_code)
        if not result:
            return None
        return self.analyze_from_result(result)

    def analyze_from_result(self, result):
        price_position = self._get_price_position()
        signals = {
            "return": self._return_signal(result),
            "risk": self._risk_signal(result),
            "technical": self._technical_signal(result),
            "price_position": self._price_position_signal(price_position),
            "holdings": self._holdings_signal(result),
        }
        final = self._final_signal(signals)
        return {
            "code": result.get("code", ""),
            "name": result.get("name", ""),
            "signals": signals,
            "final": final,
        }

    def _get_price_position(self):
        try:
            return self.market_analyzer.get_valuation_percentile()
        except Exception as exc:
            return {
                "price_percentile": 50,
                "level": "中性",
                "description": "价格分位获取失败: " + str(exc)[:40],
            }

    def _make_signal(self, name, signal, score, confidence, reasons):
        return {
            "name": name,
            "signal": signal,
            "score": round(max(0, min(100, score)), 1),
            "confidence": int(max(0, min(100, confidence))),
            "reasons": reasons,
        }

    def _return_signal(self, result):
        annual_return = result.get("annual_return", 0)
        sharpe = result.get("sharpe", 0)
        if annual_return >= 0.15 and sharpe >= 1:
            signal = "bullish"
            score = 80
        elif annual_return >= 0.05 and sharpe >= 0.5:
            signal = "neutral"
            score = 60
        else:
            signal = "bearish"
            score = 35
        confidence = min(95, 45 + abs(annual_return) * 200 + max(0, sharpe) * 10)
        reasons = [
            f"年化收益 {annual_return:.2%}",
            f"夏普比率 {sharpe:.2f}",
        ]
        return self._make_signal("收益信号", signal, score, confidence, reasons)

    def _risk_signal(self, result):
        risk = result.get("risk_analysis") or {}
        annual_vol = risk.get("annual_volatility", result.get("annual_vol", 0))
        max_drawdown = abs(risk.get("max_drawdown", result.get("max_drawdown", 0)))
        risk_level = risk.get("risk_level", "N/A")

        if annual_vol <= 0.20 and max_drawdown <= 0.20:
            signal = "bullish"
            score = 78
        elif annual_vol <= 0.35 and max_drawdown <= 0.30:
            signal = "neutral"
            score = 58
        else:
            signal = "bearish"
            score = 30

        confidence = min(95, 45 + annual_vol * 80 + max_drawdown * 80)
        reasons = [
            f"年化波动 {annual_vol:.2%}",
            f"最大回撤 {max_drawdown:.2%}",
            "风险等级 " + str(risk_level),
        ]
        return self._make_signal("风险信号", signal, score, confidence, reasons)

    def _technical_signal(self, result):
        tech_signal = result.get("tech_signal", "neutral")
        tech_score = result.get("tech_score", 0)
        drawdown = result.get("drawdown_analysis") or {}
        entry_score = drawdown.get("entry_score", 30)

        if tech_signal == "bullish" and entry_score >= 45:
            signal = "bullish"
            score = 70 + min(20, entry_score * 0.2)
        elif tech_signal == "bearish":
            signal = "bearish"
            score = 35
        else:
            signal = "neutral"
            score = 55

        confidence = min(90, 50 + abs(tech_score) * 100 + entry_score * 0.2)
        reasons = [
            "技术信号 " + tech_signal,
            "回调特征 " + drawdown.get("recommendation", "N/A"),
        ]
        return self._make_signal("技术信号", signal, score, confidence, reasons)

    def _price_position_signal(self, price_position):
        pct = price_position.get("price_percentile", price_position.get("pe_percentile", 50))
        level = price_position.get("level", "N/A")
        if pct <= 35:
            signal = "bullish"
            score = 78
        elif pct >= 75:
            signal = "bearish"
            score = 32
        else:
            signal = "neutral"
            score = 55
        confidence = min(90, 45 + abs(pct - 50))
        reasons = [
            f"市场价格分位 {pct}%",
            "分位水平 " + str(level),
        ]
        return self._make_signal("价格分位信号", signal, score, confidence, reasons)

    def _holdings_signal(self, result):
        holdings = result.get("holdings_analysis")
        if not holdings:
            return self._make_signal("持仓信号", "neutral", 50, 35, ["未获取到重仓数据"])

        risk = holdings.get("concentration_risk", "中")
        top10 = holdings.get("top10_pct", 0)
        diversification = holdings.get("diversification", "N/A")

        if risk == "低":
            signal = "bullish"
            score = 75
        elif risk == "高":
            signal = "bearish"
            score = 35
        else:
            signal = "neutral"
            score = 58

        confidence = min(90, 45 + float(top10) * 0.5)
        reasons = [
            f"前10大持仓占比 {top10}%",
            "集中度风险 " + str(risk),
            "分散度 " + str(diversification),
        ]
        return self._make_signal("持仓信号", signal, score, confidence, reasons)

    def _final_signal(self, signals):
        weights = {
            "return": 0.25,
            "risk": 0.25,
            "technical": 0.20,
            "price_position": 0.15,
            "holdings": 0.15,
        }
        weighted_score = sum(signals[key]["score"] * weight for key, weight in weights.items())

        bearish_count = sum(1 for item in signals.values() if item["signal"] == "bearish")
        bullish_count = sum(1 for item in signals.values() if item["signal"] == "bullish")

        risk_veto = signals["risk"]["signal"] == "bearish" and signals["price_position"]["signal"] == "bearish"

        # Objective multi-signal bands only — never buy/sell/DCA verdicts.
        # Remote AI is the sole decision brain for actions.
        if risk_veto:
            signal = "bearish"
            action = "风险与价格分位同弱（特征）"
        elif weighted_score >= 70 and bullish_count >= 3:
            signal = "bullish"
            action = "多信号偏强（特征）"
        elif weighted_score >= 58:
            signal = "neutral"
            action = "多信号中性偏强（特征）"
        elif bearish_count >= 3:
            signal = "bearish"
            action = "多信号偏弱（特征）"
        else:
            signal = "neutral"
            action = "多信号中性（特征）"

        confidence = int(sum(item["confidence"] for item in signals.values()) / len(signals))
        reasons = []
        for item in signals.values():
            reasons.append(item["name"] + ": " + item["signal"])
        if risk_veto:
            reasons.append("风控否决")

        return {
            "signal": signal,
            "action": action,
            "score": round(weighted_score, 1),
            "confidence": confidence,
            "reasons": reasons,
        }
