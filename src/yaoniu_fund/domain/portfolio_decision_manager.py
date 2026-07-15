"""
LEGACY — not used by the app runtime since AI-only (v6.1+).

Historical local decision manager. Kept only for offline unit tests and
reference. Do not wire this into UI or daily advisor paths; remote AI is the
sole investment judge.

All `decide()` outputs are fact/risk-gate tags only — never buy/sell verdicts.
"""

from yaoniu_fund.domain.portfolio_rebalancer import classify_fund
from yaoniu_fund.domain.portfolio_risk_manager import PortfolioRiskManager


class PortfolioDecisionManager:
    """Legacy local rules. Deprecated for product decisions."""

    def decide(
        self,
        final_signal,
        risk_result,
        existing_holding=False,
        planned_amount=0,
        portfolio_total=0,
        advice_style="平衡",
        fund_code=None,
        fund_name=None,
        budget_breaches=None,
        sell_results=None,
    ):
        final_signal = final_signal or {}
        risk_result = risk_result or {}
        advice_style = self._normalize_advice_style(advice_style)

        signal = final_signal.get("signal", "neutral")
        score = float(final_signal.get("score", 0) or 0)
        confidence = int(final_signal.get("confidence", 0) or 0)
        risk_level = risk_result.get("level", "low")

        fund_breaches = self._fund_breaches(budget_breaches, fund_code, fund_name)
        fund_sell = self._fund_sell(sell_results, fund_code)

        # Fact/risk tags only — product never uses these as trade instructions.
        if fund_sell:
            types = {s.get("type") for s in fund_sell}
            label = "触及止损线（事实）" if "stop_loss" in types else "触及止盈/回撤线（事实）"
            return self._decision(
                action=label,
                allocation="本地不生成卖出结论；是否卖出由远程 AI 判断",
                allowed_new_pct=0,
                risk_gate="blocked" if "stop_loss" in types else "limited",
                confidence=confidence,
                reasons=["卖出纪律线事实", *self._sell_reasons(fund_sell)],
            )

        if fund_breaches:
            return self._decision(
                action="风险预算超限（事实）",
                allocation="本地不生成减仓结论；是否调整由远程 AI 判断",
                allowed_new_pct=0,
                risk_gate="blocked",
                confidence=confidence,
                reasons=["风险预算超限事实", *self._breach_reasons(fund_breaches)],
            )

        if risk_level == "high":
            return self._decision(
                action="组合风险高（事实）",
                allocation="本地不生成买卖结论；是否操作由远程 AI 判断",
                allowed_new_pct=0,
                risk_gate="blocked",
                confidence=confidence,
                reasons=["组合风险高", *self._risk_reasons(risk_result)],
            )

        if existing_holding:
            return self._decision(
                action="已有持仓（事实）",
                allocation="本地不生成加仓/持有结论；是否操作由远程 AI 判断",
                allowed_new_pct=0,
                risk_gate=self._risk_gate(risk_level),
                confidence=confidence,
                reasons=[
                    f"多信号 {signal} / 评分 {score} / 风格 {advice_style}（特征）",
                    *self._risk_reasons(risk_result, limit=1),
                ],
            )

        return self._decision(
            action="未持仓（事实）",
            allocation="本地不生成买入结论；是否建仓由远程 AI 判断",
            allowed_new_pct=0,
            risk_gate=self._risk_gate(risk_level),
            confidence=confidence,
            reasons=[
                f"多信号 {signal} / 评分 {score} / 置信度 {confidence}%（特征）",
                *self._signal_reasons(final_signal),
            ],
        )

    @staticmethod
    def _decision(action, allocation, allowed_new_pct, risk_gate, confidence, reasons):
        return {
            "action": action,
            "allocation": allocation,
            "allowed_new_pct": allowed_new_pct,
            "risk_gate": risk_gate,
            "confidence": confidence,
            "reasons": [reason for reason in reasons if reason],
        }

    @staticmethod
    def _risk_gate(risk_level):
        if risk_level == "medium":
            return "limited"
        if risk_level == "high":
            return "blocked"
        return "open"

    @staticmethod
    def _risk_reasons(risk_result, limit=2):
        return list((risk_result or {}).get("reasons", []))[:limit]

    @staticmethod
    def _signal_reasons(final_signal, limit=2):
        return list((final_signal or {}).get("reasons", []))[:limit]

    @staticmethod
    def _normalize_advice_style(value):
        text = str(value or "平衡").strip()
        aliases = {"稳健": "保守", "谨慎": "保守", "默认": "平衡", "进取": "激进"}
        text = aliases.get(text, text)
        return text if text in {"保守", "平衡", "激进"} else "平衡"

    @staticmethod
    def _fund_breaches(budget_breaches, fund_code, fund_name):
        results = []
        for breach in budget_breaches or []:
            if fund_code and str(breach.get("fund_code", "")) == str(fund_code):
                results.append(breach)
            elif fund_name and fund_name in str(breach.get("name", "")):
                results.append(breach)
        return results

    @staticmethod
    def _fund_sell(sell_results, fund_code):
        for item in sell_results or []:
            if fund_code and str(item.get("code", "")) == str(fund_code):
                return item.get("signals") or []
        return []

    @staticmethod
    def _breach_reasons(breaches):
        return [
            str(b.get("dimension_label", "")) + "「" + str(b.get("name", "")) + "」超限" for b in (breaches or [])[:2]
        ]

    @staticmethod
    def _sell_reasons(signals):
        return [str(s.get("detail") or s.get("label") or "") for s in (signals or [])[:2]]


# Silence unused import warnings for offline reference.
_ = (classify_fund, PortfolioRiskManager)
