"""
专业基金领域分析引擎 v2.0
参考 ai-hedge-fund 完整框架，包含：
1. 技术分析（5策略加权）
2. 基本面分析（持仓质量）
3. 风险管理（波动率调整、相关性分析）
4. 回调买入分析（择时）
5. 因子分析（价值/成长/动量/质量）
6. 尾部风险分析（黑天鹅保护）
7. 流动性分析
8. 市场情绪分析
9. 组合优化建议
"""

import math
import re
from datetime import datetime, timedelta

import akshare as ak
import numpy as np
import pandas as pd


def _parse_report_period(text):
    """从 akshare 季报文本（如"2025年1季度股票投资明细"）解析为季度末日期字符串。

    返回该季度最后一个自然月的最后一天（1季度→03-31，2→06-30，3→09-30，4→12-31），
    用于归因层判断重仓数据是否过期。解析失败返回空串。
    """
    text = str(text or "")
    m = re.search(r"(\d{4})\D*?年?\D*?(\d)\D*?季度", text)
    if not m:
        return ""
    year = int(m.group(1))
    quarter = int(m.group(2))
    last_day = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}.get(quarter, "")
    return f"{year}-{last_day}" if last_day else ""


def _classify_fund_type(annual_vol, holdings_analysis=None):
    """按年化波动率粗分基金类型，用于评分阈值差异化。

    股票型基金波动大、债基/货基波动小，用同一套年化/回撤/夏普门槛会让债基
    系统性高估、成长基系统性低估。这里用波动率分档：
      - low_risk（固收类）：年化波动 < 8%
      - balanced（均衡/宽基）：8%–18%
      - growth（成长/行业/QDII）：≥ 18%
    无波动数据时按重仓集中度辅助判断。
    """
    vol = abs(float(annual_vol or 0))
    if vol <= 0 and holdings_analysis:
        conc = str((holdings_analysis or {}).get("concentration_risk", ""))
        if conc == "低":
            return "low_risk"
        if conc == "高":
            return "growth"
        return "balanced"
    if vol < 0.08:
        return "low_risk"
    if vol < 0.18:
        return "balanced"
    return "growth"


def _period_return(nav, days):
    """Simple trailing return over ~trading days; None if insufficient history."""
    if nav is None or len(nav) < 2 or days <= 0:
        return None
    if len(nav) <= days:
        start = float(nav.iloc[0])
    else:
        start = float(nav.iloc[-days - 1])
    end = float(nav.iloc[-1])
    if start <= 0:
        return None
    return round(end / start - 1, 4)


def _build_nav_path_summary(nav, max_points=48):
    """Compact NAV path for remote AI — denser than a score, cheaper than full series."""
    if nav is None or len(nav) < 2:
        return None
    try:
        n = len(nav)
        step = max(1, n // max_points)
        points = []
        for i in range(0, n, step):
            idx = nav.index[i]
            date_str = str(idx)[:10]
            points.append({"d": date_str, "nav": round(float(nav.iloc[i]), 4)})
        last_pt = {"d": str(nav.index[-1])[:10], "nav": round(float(nav.iloc[-1]), 4)}
        if not points or points[-1].get("d") != last_pt["d"]:
            points.append(last_pt)
        peak = float(nav.max())
        last = float(nav.iloc[-1])
        return {
            "points": points[-max_points:],
            "point_count": len(points[-max_points:]),
            "latest_nav": round(last, 4),
            "history_high_nav": round(peak, 4),
            "from_high_pct": round((last / peak - 1) * 100, 2) if peak > 0 else None,
            "return_5d": _period_return(nav, 5),
            "return_20d": _period_return(nav, 20),
            "return_60d": _period_return(nav, 60),
            "return_120d": _period_return(nav, 120),
            "return_252d": _period_return(nav, 252),
            "obs_days": n,
        }
    except Exception:
        return None


def _rolling_annual_return(nav, window):
    """近 window 个交易日的年化收益；数据不足返回 None。"""
    if nav is None or len(nav) < window or window <= 0:
        return None
    segment = nav.iloc[-window:]
    total = segment.iloc[-1] / segment.iloc[0] - 1
    n_years = window / 252
    if n_years <= 0:
        return None
    return (1 + total) ** (1 / n_years) - 1


class TechnicalAnalyzer:
    """技术分析引擎 - 5策略加权"""

    @staticmethod
    def calculate_ema(series, window):
        return series.ewm(span=window, adjust=False).mean()

    @staticmethod
    def calculate_rsi(prices, period=14):
        delta = prices.diff()
        gain = delta.where(delta > 0, 0).fillna(0)
        loss = (-delta.where(delta < 0, 0)).fillna(0)
        # Wilder 平滑（与主流行情软件一致）：用 ewm(alpha=1/period) 而非 SMA，
        # 否则 RSI 值会与外部行情软件有系统性偏差，超买超卖判断对不齐。
        avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, 1e-10)
        return 100 - (100 / (1 + rs))

    @staticmethod
    def calculate_bollinger_bands(prices, window=20):
        sma = prices.rolling(window).mean()
        std_dev = prices.rolling(window).std()
        upper = sma + (std_dev * 2)
        lower = sma - (std_dev * 2)
        return upper, lower

    @staticmethod
    def calculate_adx(high, low, close, period=14):
        high = pd.Series(high).reset_index(drop=True)
        low = pd.Series(low).reset_index(drop=True)
        close = pd.Series(close).reset_index(drop=True)
        high_low = high - low
        high_close = abs(high - close.shift())
        low_close = abs(low - close.shift())
        tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)

        up_move = high - high.shift()
        down_move = low.shift() - low
        plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0)
        minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0)

        plus_di = 100 * (pd.Series(plus_dm, index=tr.index).ewm(span=period).mean() / tr.ewm(span=period).mean())
        minus_di = 100 * (pd.Series(minus_dm, index=tr.index).ewm(span=period).mean() / tr.ewm(span=period).mean())
        denom = (plus_di + minus_di).replace(0, 1e-10)
        dx = 100 * abs(plus_di - minus_di) / denom
        adx = dx.ewm(span=period).mean()
        return adx

    @staticmethod
    def calculate_atr(high, low, close, period=14):
        high_low = high - low
        high_close = abs(high - close.shift())
        low_close = abs(low - close.shift())
        tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
        return tr.rolling(period).mean()

    @staticmethod
    def calculate_hurst(prices, max_lag=20):
        prices_arr = pd.Series(prices).dropna().to_numpy(dtype=float)
        if len(prices_arr) < max_lag + 2:
            return 0.5
        lags = range(2, min(max_lag, len(prices_arr) - 1))
        tau = [max(1e-8, np.sqrt(np.std(prices_arr[lag:] - prices_arr[:-lag]))) for lag in lags]
        try:
            reg = np.polyfit(np.log(list(lags)), np.log(tau), 1)
            return reg[0]
        except Exception:
            return 0.5

    def analyze(self, prices):
        if prices is None or len(prices) < 60:
            return None

        returns = prices.pct_change().dropna()

        # 1. 趋势分析
        ema_8 = self.calculate_ema(prices, 8)
        ema_21 = self.calculate_ema(prices, 21)
        ema_55 = self.calculate_ema(prices, 55)

        short_trend = ema_8.iloc[-1] > ema_21.iloc[-1]
        medium_trend = ema_21.iloc[-1] > ema_55.iloc[-1]

        if short_trend and medium_trend:
            trend_signal = "bullish"
        elif not short_trend and not medium_trend:
            trend_signal = "bearish"
        else:
            trend_signal = "neutral"

        # 2. 均值回归
        bb_upper, bb_lower = self.calculate_bollinger_bands(prices)
        rsi = self.calculate_rsi(prices)
        z_score = (prices - prices.rolling(50).mean()) / prices.rolling(50).std()

        bb_pos = (
            (prices.iloc[-1] - bb_lower.iloc[-1]) / (bb_upper.iloc[-1] - bb_lower.iloc[-1])
            if (bb_upper.iloc[-1] - bb_lower.iloc[-1]) > 0
            else 0.5
        )

        if z_score.iloc[-1] < -2 and bb_pos < 0.2:
            mr_signal = "bullish"
        elif z_score.iloc[-1] > 2 and bb_pos > 0.8:
            mr_signal = "bearish"
        else:
            mr_signal = "neutral"

        # 3. 动量分析
        mom_1m = returns.rolling(21).sum().iloc[-1]
        mom_3m = returns.rolling(63).sum().iloc[-1] if len(returns) >= 63 else 0
        mom_6m = returns.rolling(126).sum().iloc[-1] if len(returns) >= 126 else 0

        momentum_score = 0.4 * mom_1m + 0.3 * mom_3m + 0.3 * mom_6m

        if momentum_score > 0.05:
            mom_signal = "bullish"
        elif momentum_score < -0.05:
            mom_signal = "bearish"
        else:
            mom_signal = "neutral"

        # 4. 波动率分析
        hist_vol = returns.rolling(21).std() * math.sqrt(252)
        vol_ma = hist_vol.rolling(63).mean()
        vol_regime = hist_vol.iloc[-1] / vol_ma.iloc[-1] if vol_ma.iloc[-1] > 0 else 1

        if vol_regime < 0.8:
            vol_signal = "bullish"
        elif vol_regime > 1.2:
            vol_signal = "bearish"
        else:
            vol_signal = "neutral"

        # 5. 统计分析
        hurst = self.calculate_hurst(prices)
        skew = returns.rolling(63).skew().iloc[-1] if len(returns) >= 63 else 0

        if hurst < 0.4 and skew > 1:
            stat_signal = "bullish"
        elif hurst < 0.4 and skew < -1:
            stat_signal = "bearish"
        else:
            stat_signal = "neutral"

        # 加权综合
        signals = {
            "trend": trend_signal,
            "mean_reversion": mr_signal,
            "momentum": mom_signal,
            "volatility": vol_signal,
            "statistical": stat_signal,
        }
        weights = {"trend": 0.25, "mean_reversion": 0.20, "momentum": 0.25, "volatility": 0.15, "statistical": 0.15}

        signal_values = {"bullish": 1, "neutral": 0, "bearish": -1}
        weighted_sum = sum(signal_values[s] * w for s, w in zip(signals.values(), weights.values()))

        if weighted_sum > 0.2:
            overall = "bullish"
        elif weighted_sum < -0.2:
            overall = "bearish"
        else:
            overall = "neutral"

        return {
            "overall_signal": overall,
            "weighted_score": round(weighted_sum, 3),
            "trend": trend_signal,
            "mean_reversion": mr_signal,
            "momentum": mom_signal,
            "volatility": vol_signal,
            "statistical": stat_signal,
            "rsi": round(float(rsi.iloc[-1]), 1) if not pd.isna(rsi.iloc[-1]) else 50,
            "z_score": round(float(z_score.iloc[-1]), 2) if not pd.isna(z_score.iloc[-1]) else 0,
            "hurst": round(hurst, 2),
            "momentum_1m": round(mom_1m, 4),
            "momentum_3m": round(mom_3m, 4),
            "vol_regime": round(vol_regime, 2),
            "bb_position": round(bb_pos, 2),
        }


class DrawdownAnalyzer:
    """回调买入分析器"""

    @staticmethod
    def analyze_drawdown_entry(prices):
        """分析当前是否是好的回调买入点"""
        if prices is None or len(prices) < 60:
            return None

        current = prices.iloc[-1]
        peak = prices.max()
        if peak <= 0:
            return None
        drawdown = (current - peak) / peak

        # 历史回撤统计
        rolling_max = prices.expanding().max()
        historical_drawdowns = (prices - rolling_max) / rolling_max

        # 回撤分布
        dd_mean = historical_drawdowns.mean()
        dd_std = historical_drawdowns.std()
        current_dd_zscore = (drawdown - dd_mean) / dd_std if dd_std > 0 else 0

        # 当前这轮回撤持续时间：从最近一次净值高点算起，而不是历史最大回撤点。
        latest_peak = prices.cummax().iloc[-1]
        peak_positions = np.flatnonzero(np.isclose(prices.astype(float).to_numpy(), float(latest_peak)))
        latest_peak_pos = int(peak_positions[-1]) if len(peak_positions) else len(prices) - 1
        days_in_drawdown = max(0, len(prices) - latest_peak_pos - 1)

        # 回调深度评估
        if drawdown < -0.30:
            depth = "深度回调"
            entry_score = 90
        elif drawdown < -0.20:
            depth = "中度回调"
            entry_score = 75
        elif drawdown < -0.10:
            depth = "轻度回调"
            entry_score = 60
        elif drawdown < -0.05:
            depth = "微幅回调"
            entry_score = 45
        else:
            depth = "无明显回调"
            entry_score = 30

        # 趋势确认
        if len(prices) >= 20:
            ma20 = prices.rolling(20).mean().iloc[-1]
            above_ma20 = current > ma20
        else:
            above_ma20 = True

        # 趋势企稳确认：近 15 日 MA20 不应继续下行，避免把"持续下跌的烂基金"
        # 当成回调买点（越跌越买的飞刀风险）。
        trend_stabilized = True
        if len(prices) >= 40:
            ma20_series = prices.rolling(20).mean()
            ma20_now = ma20_series.iloc[-1]
            ma20_prev = ma20_series.iloc[-15]
            if pd.notna(ma20_now) and pd.notna(ma20_prev):
                trend_stabilized = float(ma20_now) >= float(ma20_prev)

        # Depth/trend feature tags only — NOT buy/sell advice.
        # Legacy key name `recommendation` kept for storage/scanner compat.
        if drawdown < -0.20 and not above_ma20 and trend_stabilized:
            recommendation = "深回调且趋势企稳"
            confidence = 85
        elif drawdown < -0.20 and not above_ma20 and not trend_stabilized:
            recommendation = "深回调但趋势未稳"
            confidence = 35
        elif drawdown < -0.15 and current_dd_zscore < -1:
            recommendation = "中深回调特征"
            confidence = 70
        elif drawdown < -0.10:
            recommendation = "浅回调特征"
            confidence = 55
        else:
            recommendation = "回调特征不足"
            confidence = 40

        return {
            "current_drawdown": round(drawdown, 4),
            "depth": depth,
            "entry_score": entry_score,
            "recommendation": recommendation,
            "confidence": confidence,
            "current_dd_zscore": round(current_dd_zscore, 2),
            "days_in_drawdown": days_in_drawdown,
            "above_ma20": above_ma20,
            "trend_stabilized": trend_stabilized,
            "peak": round(float(peak), 4),
            "current": round(float(current), 4),
        }


class RiskAnalyzer:
    """风险管理分析器"""

    @staticmethod
    def analyze_risk(prices):
        """综合风险分析"""
        if prices is None or len(prices) < 60:
            return None

        returns = prices.pct_change().dropna()

        # 波动率
        daily_vol = returns.std()
        annual_vol = daily_vol * math.sqrt(252)

        # 波动率百分位
        rolling_vol = returns.rolling(21).std() * math.sqrt(252)
        vol_percentile = (rolling_vol <= annual_vol).mean() * 100

        # 最大回撤
        cummax = prices.cummax()
        drawdown = (prices - cummax) / cummax
        max_dd = drawdown.min()

        # 尾部风险 (VaR 95%)
        var_95 = np.percentile(returns, 5) if len(returns) > 20 else 0

        # CVaR (条件风险价值)
        cvar_95 = returns[returns <= var_95].mean() if len(returns[returns <= var_95]) > 0 else var_95

        # 偏度和峰度
        skewness = returns.skew()
        kurtosis = returns.kurtosis()

        # 风险等级
        if annual_vol < 0.15:
            risk_level = "低风险"
        elif annual_vol < 0.25:
            risk_level = "中低风险"
        elif annual_vol < 0.35:
            risk_level = "中等风险"
        elif annual_vol < 0.50:
            risk_level = "中高风险"
        else:
            risk_level = "高风险"

        return {
            "annual_volatility": round(annual_vol, 4),
            "daily_volatility": round(daily_vol, 6),
            "volatility_percentile": round(vol_percentile, 1),
            "max_drawdown": round(max_dd, 4),
            "var_95": round(var_95, 4),
            "cvar_95": round(cvar_95, 4),
            "skewness": round(skewness, 2),
            "kurtosis": round(kurtosis, 2),
            "risk_level": risk_level,
        }


class FactorAnalyzer:
    """因子分析器"""

    @staticmethod
    def analyze_factors(prices):
        """分析基金风格因子"""
        if prices is None or len(prices) < 60:
            return None

        returns = prices.pct_change().dropna()

        # 动量因子
        mom_1m = returns.rolling(21).sum().iloc[-1] if len(returns) >= 21 else 0
        mom_3m = returns.rolling(63).sum().iloc[-1] if len(returns) >= 63 else 0
        mom_6m = returns.rolling(126).sum().iloc[-1] if len(returns) >= 126 else 0

        # 质量因子（基于波动率调整收益）
        sharpe = (returns.mean() * 252 - 0.03) / (returns.std() * math.sqrt(252)) if returns.std() > 0 else 0
        neg_returns = returns[returns < 0]
        if len(neg_returns) >= 2:
            sortino_vol = neg_returns.std() * math.sqrt(252)
        else:
            sortino_vol = 0.0001
        sortino = (returns.mean() * 252 - 0.03) / sortino_vol

        # 价值因子（基于PE/PB代理）
        if len(prices) >= 252:
            year_return = prices.iloc[-1] / prices.iloc[-252] - 1
        else:
            year_return = prices.iloc[-1] / prices.iloc[0] - 1

        # 成长因子（基于收益加速）
        if len(returns) >= 63:
            recent_return = returns.tail(63).sum()
            earlier_return = returns.iloc[-126:-63].sum() if len(returns) >= 126 else 0
            growth_factor = recent_return - earlier_return
        else:
            growth_factor = 0

        # 因子暴露度
        factors = {}
        if mom_3m > 0.10:
            factors["momentum"] = "强动量"
        elif mom_3m > 0:
            factors["momentum"] = "正动量"
        elif mom_3m > -0.10:
            factors["momentum"] = "弱动量"
        else:
            factors["momentum"] = "负动量"

        if sharpe > 1.5:
            factors["quality"] = "高质量"
        elif sharpe > 0.8:
            factors["quality"] = "中高质量"
        else:
            factors["quality"] = "一般质量"

        if growth_factor > 0.05:
            factors["growth"] = "成长型"
        elif growth_factor > -0.05:
            factors["growth"] = "平衡型"
        else:
            factors["growth"] = "价值型"

        return {
            "momentum_1m": round(mom_1m, 4),
            "momentum_3m": round(mom_3m, 4),
            "momentum_6m": round(mom_6m, 4),
            "sharpe_ratio": round(sharpe, 2),
            "sortino_ratio": round(sortino, 2),
            "year_return": round(year_return, 4),
            "growth_factor": round(growth_factor, 4),
            "factors": factors,
        }


class HoldingsAnalyzer:
    """重仓分析器"""

    def __init__(self):
        self._holding_cache = {}
        self._holding_cache_max = 100
        self._us_stock = None

    def _get_us_stock_analyzer(self):
        if self._us_stock is None:
            from yaoniu_fund.infrastructure.providers.us_stock import USStockData

            self._us_stock = USStockData()
        return self._us_stock

    def get_holdings(self, code):
        # Day-scoped: avoid sticky multi-day process reuse of empty/failed pulls.
        cache_key = str(code).strip() + "_" + datetime.now().strftime("%Y-%m-%d")
        if cache_key in self._holding_cache:
            return self._holding_cache[cache_key]

        current_year = datetime.now().year
        for year in range(current_year, current_year - 4, -1):
            try:
                df = ak.fund_portfolio_hold_em(symbol=code, date=str(year))
                if df is not None and not df.empty:
                    self._holding_cache[cache_key] = df
                    if len(self._holding_cache) > self._holding_cache_max:
                        oldest = list(self._holding_cache.keys())[0]
                        del self._holding_cache[oldest]
                    return df
            except Exception:
                continue
        return pd.DataFrame()

    def analyze(self, code):
        """深度分析基金重仓"""
        df = self.get_holdings(code)
        if df is None or df.empty:
            return None

        total = len(df)
        if total == 0:
            return None

        top10_pct = df.head(10)["占净值比例"].astype(float).sum() if "占净值比例" in df.columns else 0

        top5 = []
        for _, row in df.head(5).iterrows():
            top5.append(
                {
                    "code": str(row.get("股票代码", "")),
                    "name": str(row.get("股票名称", "")),
                    "pct": float(row.get("占净值比例", 0)),
                }
            )

        if top10_pct > 70:
            concentration = "高度集中"
            concentration_risk = "高"
        elif top10_pct > 50:
            concentration = "中度集中"
            concentration_risk = "中"
        else:
            concentration = "分散"
            concentration_risk = "低"

        industry_count = {}
        industry_pct = {}
        for _, row in df.iterrows():
            name = str(row.get("股票名称", ""))
            pct = float(row.get("占净值比例", 0))
            industry = "其他"
            # Coarse name-keyword buckets for AI exposure only (not a scoring engine).
            if any(
                k in name
                for k in [
                    "苹果",
                    "微软",
                    "谷歌",
                    "英伟达",
                    "芯片",
                    "半导体",
                    "集成电路",
                    "电子",
                    "通信",
                    "光模块",
                    "软件",
                    "计算机",
                    "人工智能",
                    "中际旭创",
                    "北方华创",
                    "寒武纪",
                    "海光",
                    "中芯",
                    "台积电",
                    "META",
                    "MSFT",
                    "NVDA",
                    "GOOGL",
                    "AAPL",
                    "TSM",
                ]
            ):
                industry = "科技"
            elif any(
                k in name
                for k in [
                    "亚马逊",
                    "特斯拉",
                    "消费",
                    "白酒",
                    "食品",
                    "饮料",
                    "家电",
                    "AMZN",
                    "TSLA",
                    "COST",
                ]
            ):
                industry = "消费"
            elif any(k in name for k in ["银行", "金融", "保险", "证券", "JPM", "BAC"]):
                industry = "金融"
            elif any(k in name for k in ["医药", "生物", "医疗", "药业", "JNJ", "PFE"]):
                industry = "医药"
            elif any(
                k in name
                for k in [
                    "能源",
                    "石油",
                    "新能源",
                    "光伏",
                    "电池",
                    "锂电",
                    "储能",
                    "宁德",
                    "比亚迪",
                    "XOM",
                    "CVX",
                ]
            ):
                industry = "能源"
            industry_count[industry] = industry_count.get(industry, 0) + 1
            industry_pct[industry] = industry_pct.get(industry, 0) + pct

        if len(industry_count) >= 4:
            diversification = "高度分散"
        elif len(industry_count) >= 3:
            diversification = "中度分散"
        else:
            diversification = "集中"

        # 提取季报报告期（akshare 最后一列"季度"，如"2025年1季度股票投资明细"），
        # 用于归因层标注重仓数据时效，避免用滞后季报解释当日涨跌。
        report_period = ""
        report_date = ""
        if "季度" in df.columns and len(df) > 0:
            period_text = str(df.iloc[0].get("季度", ""))
            report_period = period_text.replace("股票投资明细", "").strip()
            report_date = _parse_report_period(period_text)

        # 分析重仓个股
        top5_analysis = []
        us_analyzer = self._get_us_stock_analyzer()
        for stock in top5:
            symbol = stock["code"]
            # 只分析美股（以字母开头的代码）
            if symbol and symbol[0].isalpha():
                stock_info = us_analyzer.analyze_stock(symbol)
                if stock_info:
                    stock_info["weight"] = stock["pct"]
                    top5_analysis.append(stock_info)

        # 计算重仓股平均评分
        avg_stock_score = 0
        if top5_analysis:
            avg_stock_score = sum(s["score"] for s in top5_analysis) / len(top5_analysis)

        return {
            "total": total,
            "top10_pct": round(top10_pct, 2),
            "top5": top5,
            "top5_analysis": top5_analysis,
            "avg_stock_score": round(avg_stock_score, 1),
            "concentration": concentration,
            "concentration_risk": concentration_risk,
            "industry_count": industry_count,
            "industry_pct": {k: round(v, 2) for k, v in industry_pct.items()},
            "diversification": diversification,
            "holdings_quality": "高"
            if concentration_risk == "低" and diversification == "高度分散"
            else ("中" if concentration_risk != "高" else "低"),
            "report_period": report_period,
            "report_date": report_date,
        }


class CorrelationAnalyzer:
    """相关性分析器"""

    @staticmethod
    def analyze_correlation(prices_dict):
        """分析多只基金的相关性"""
        if len(prices_dict) < 2:
            return None

        returns_dict = {}
        for name, prices in prices_dict.items():
            if prices is not None and len(prices) > 30:
                returns_dict[name] = prices.pct_change().dropna()

        if len(returns_dict) < 2:
            return None

        returns_df = pd.DataFrame(returns_dict)
        corr_matrix = returns_df.corr()

        avg_corr = corr_matrix.values[np.triu_indices_from(corr_matrix.values, 1)].mean()

        max_corr = -1
        max_pair = ("", "")
        for i in range(len(corr_matrix)):
            for j in range(i + 1, len(corr_matrix)):
                if corr_matrix.iloc[i, j] > max_corr:
                    max_corr = corr_matrix.iloc[i, j]
                    max_pair = (corr_matrix.index[i], corr_matrix.columns[j])

        return {
            "avg_correlation": round(avg_corr, 3),
            "max_correlation": round(max_corr, 3),
            "max_pair": max_pair,
            "diversification_score": round((1 - avg_corr) * 100, 1),
        }


class LiquidityAnalyzer:
    """流动性分析器"""

    @staticmethod
    def analyze_liquidity(prices):
        """分析基金流动性"""
        if prices is None or len(prices) < 20:
            return None

        returns = prices.pct_change().dropna()

        # 日均波动
        daily_range = (prices - prices.shift(1)).abs() / prices.shift(1)
        avg_daily_range = daily_range.replace([np.inf, -np.inf], np.nan).dropna().mean()

        # 波动率稳定性
        rolling_vol = returns.rolling(20).std()
        vol_stability = 1 - (rolling_vol.std() / rolling_vol.mean()) if rolling_vol.mean() > 0 else 0

        # 流动性评分
        if avg_daily_range < 0.01:
            liquidity = "高流动性"
            score = 90
        elif avg_daily_range < 0.02:
            liquidity = "中高流动性"
            score = 75
        elif avg_daily_range < 0.03:
            liquidity = "中等流动性"
            score = 60
        elif avg_daily_range < 0.05:
            liquidity = "中低流动性"
            score = 45
        else:
            liquidity = "低流动性"
            score = 30

        return {
            "avg_daily_range": round(avg_daily_range, 4),
            "volatility_stability": round(vol_stability, 3),
            "liquidity_level": liquidity,
            "liquidity_score": score,
        }


class SentimentAnalyzer:
    """市场情绪分析器"""

    @staticmethod
    def analyze_sentiment(prices):
        """分析市场情绪"""
        if prices is None or len(prices) < 60:
            return None

        returns = prices.pct_change().dropna()

        # 近期涨跌
        mom_5d = returns.tail(5).sum()
        mom_20d = returns.tail(20).sum()
        mom_60d = returns.tail(60).sum()

        # 波动率情绪
        vol_20d = returns.tail(20).std() * math.sqrt(252)
        vol_60d = returns.tail(60).std() * math.sqrt(252)
        vol_change = vol_20d / vol_60d if vol_60d > 0 else 1

        # 情绪评分
        score = 50
        if mom_5d > 0.03:
            score += 15
        elif mom_5d > 0:
            score += 5
        elif mom_5d < -0.03:
            score -= 15
        else:
            score -= 5

        if mom_20d > 0.05:
            score += 15
        elif mom_20d > 0:
            score += 5
        elif mom_20d < -0.05:
            score -= 15
        else:
            score -= 5

        if vol_change < 0.8:
            score += 10
        elif vol_change > 1.2:
            score -= 10

        score = max(0, min(100, score))

        if score >= 70:
            level = "贪婪"
        elif score >= 55:
            level = "偏多"
        elif score >= 45:
            level = "中性"
        elif score >= 30:
            level = "偏空"
        else:
            level = "恐慌"

        return {
            "score": score,
            "level": level,
            "momentum_5d": round(mom_5d, 4),
            "momentum_20d": round(mom_20d, 4),
            "momentum_60d": round(mom_60d, 4),
            "volatility_change": round(vol_change, 2),
        }


class PortfolioOptimizer:
    """组合优化器"""

    @staticmethod
    def optimize(holdings_data, total_value):
        """给出组合优化建议"""
        if not holdings_data or total_value <= 0:
            return None

        # 当前配置
        us_pct = (
            sum(
                h["amount"]
                for h in holdings_data
                if any(k in h["name"] for k in ["纳斯达克", "标普", "QDII", "全球", "美国"])
            )
            / total_value
            * 100
        )
        a_pct = (
            sum(h["amount"] for h in holdings_data if any(k in h["name"] for k in ["沪深", "中证", "创业板", "上证"]))
            / total_value
            * 100
        )
        bond_pct = (
            sum(h["amount"] for h in holdings_data if any(k in h["name"] for k in ["债", "货币"])) / total_value * 100
        )

        # 目标配置
        target = {"美股": 30, "A股": 40, "债券": 20, "现金": 10}

        # 偏差分析
        deviations = {
            "美股": us_pct - target["美股"],
            "A股": a_pct - target["A股"],
            "债券": bond_pct - target["债券"],
        }

        # Structural deviation facts only — no buy/sell language.
        suggestions = []
        for asset, dev in deviations.items():
            if dev > 10:
                suggestions.append(asset + " 相对参考目标偏高约 " + f"{dev:.0f}" + "%（事实）")
            elif dev < -10:
                suggestions.append(asset + " 相对参考目标偏低约 " + f"{abs(dev):.0f}" + "%（事实）")

        return {
            "current": {"美股": round(us_pct, 1), "A股": round(a_pct, 1), "债券": round(bond_pct, 1)},
            "target": target,
            "deviations": {k: round(v, 1) for k, v in deviations.items()},
            "suggestions": suggestions,
        }


class FundAnalyzer:
    """专业基金分析器 - 全方位分析"""

    def __init__(self):
        self.tech = TechnicalAnalyzer()
        self.drawdown = DrawdownAnalyzer()
        self.risk = RiskAnalyzer()
        self.factor = FactorAnalyzer()
        self.holdings = HoldingsAnalyzer()
        self.correlation = CorrelationAnalyzer()
        self.liquidity = LiquidityAnalyzer()
        self.sentiment = SentimentAnalyzer()
        self.optimizer = PortfolioOptimizer()
        self._nav_cache = {}
        self._analysis_cache = {}
        self._analysis_cache_max = 200
        self._fund_names = None
        self._fund_names_time = None

    def _load_fund_names(self):
        now = datetime.now()
        if self._fund_names is not None and self._fund_names_time is not None:
            if now - self._fund_names_time < timedelta(hours=24):
                return
        try:
            self._fund_names = ak.fund_name_em()
            self._fund_names_time = now
        except Exception as e:
            print(f"加载基金名称列表失败: {e}")
            self._fund_names = pd.DataFrame()

    def get_fund_name(self, code):
        self._load_fund_names()
        if self._fund_names is not None and not self._fund_names.empty:
            row = self._fund_names[self._fund_names["基金代码"] == code]
            if not row.empty:
                return str(row.iloc[0]["基金简称"])
        return code

    def get_nav(self, code):
        # Day-scoped key: long-running Streamlit processes must re-fetch after T+1 NAV
        # updates. Bare code keys previously stuck forever for the process lifetime.
        cache_key = str(code).strip() + "_" + datetime.now().strftime("%Y-%m-%d")
        if cache_key in self._nav_cache:
            return self._nav_cache[cache_key]
        import time

        for attempt in range(3):
            try:
                if attempt > 0:
                    time.sleep(2)
                df = ak.fund_open_fund_info_em(symbol=code, indicator="单位净值走势")
                if df is not None and not df.empty:
                    nav_column = "累计净值" if "累计净值" in df.columns else "单位净值"
                    nav = df[nav_column].astype(float)
                    date_column = next((col for col in ["净值日期", "日期", "date"] if col in df.columns), None)
                    if date_column:
                        nav.index = pd.to_datetime(df[date_column], errors="coerce")
                        nav = nav[nav.index.notna()]
                    self._nav_cache[cache_key] = nav
                    # Cap process memory; drop oldest keys (insertion order).
                    while len(self._nav_cache) > 200:
                        oldest = next(iter(self._nav_cache))
                        del self._nav_cache[oldest]
                    return nav
            except Exception as e:
                if attempt == 2:
                    print(f"获取基金{code}净值走势失败: {e}")
        return pd.Series()

    def analyze(self, code):
        """全方位专业分析 - 带缓存"""
        # 检查缓存（同一天内有效）
        cache_key = code + "_" + datetime.now().strftime("%Y-%m-%d")
        if cache_key in self._analysis_cache:
            return self._analysis_cache[cache_key]

        nav = self.get_nav(code)
        if nav is None or len(nav) < 30:
            return None

        # 1. 技术分析
        tech = self.tech.analyze(nav)

        # 2. 回调买入分析
        drawdown_analysis = self.drawdown.analyze_drawdown_entry(nav)

        # 3. 风险分析
        risk_analysis = self.risk.analyze_risk(nav)

        # 4. 因子分析
        factor_analysis = self.factor.analyze_factors(nav)

        # 5. 重仓分析
        holdings_analysis = self.holdings.analyze(code)

        # 6. 流动性分析
        liquidity_analysis = self.liquidity.analyze_liquidity(nav)

        # 7. 市场情绪分析
        sentiment_analysis = self.sentiment.analyze_sentiment(nav)

        # 基础指标
        returns = nav.pct_change().dropna()
        if nav.iloc[0] <= 0:
            return None
        total_return = nav.iloc[-1] / nav.iloc[0] - 1
        n_years = max(len(nav) / 252, 0.5)
        annual_return = (1 + total_return) ** (1 / n_years) - 1
        annual_vol = returns.std() * math.sqrt(252)
        max_dd = ((nav - nav.cummax()) / nav.cummax()).min()
        sharpe = (annual_return - 0.03) / annual_vol if annual_vol > 0 else 0
        neg_returns = returns[returns < 0]
        if len(neg_returns) >= 2:
            sortino_vol = neg_returns.std() * math.sqrt(252)
        else:
            sortino_vol = 0.0001
        sortino = (annual_return - 0.03) / sortino_vol
        calmar = annual_return / abs(max_dd) if max_dd != 0 else 0
        win_rate = (returns > 0).sum() / len(returns) * 100

        # 滚动年化收益：近1年/近3年，避免全历史光环掩盖近期恶化。
        # 数据不足对应窗口时返回 None，由展示层标注"数据不足"。
        annual_return_1y = _rolling_annual_return(nav, 252)
        annual_return_3y = _rolling_annual_return(nav, 252 * 3)

        # 综合评分（按波动率分类型调整阈值，避免债基系统性高估、成长基系统性低估）
        fund_type = _classify_fund_type(annual_vol, holdings_analysis)
        score = self._calculate_score(
            annual_return,
            max_dd,
            sharpe,
            sortino,
            calmar,
            win_rate,
            tech,
            drawdown_analysis,
            risk_analysis,
            factor_analysis,
            holdings_analysis,
            fund_type=fund_type,
        )

        # Quality band only (legacy key name `action` kept for storage/UI compat).
        # This is NOT a buy/sell recommendation — remote AI is the decision brain.
        quality_band = self._get_quality_band(score)

        # 评级
        grade = self._get_grade(score)

        path_summary = _build_nav_path_summary(nav)
        result = {
            "code": code,
            "name": self.get_fund_name(code),
            "score": score,
            "grade": grade,
            "action": quality_band,
            "quality_band": quality_band,
            "annual_return": round(annual_return, 4),
            "annual_return_1y": round(annual_return_1y, 4) if annual_return_1y is not None else None,
            "annual_return_3y": round(annual_return_3y, 4) if annual_return_3y is not None else None,
            "annual_vol": round(annual_vol, 4),
            "max_drawdown": round(max_dd, 4),
            "sharpe": round(sharpe, 2),
            "sortino": round(sortino, 2),
            "calmar": round(calmar, 2),
            "win_rate": round(win_rate, 1),
            "tech_signal": tech["overall_signal"] if tech else "neutral",
            "tech_score": round(tech["weighted_score"], 3) if tech else 0,
            "tech_detail": {
                "momentum_1m": tech.get("momentum_1m") if tech else None,
                "momentum_3m": tech.get("momentum_3m") if tech else None,
                "rsi": tech.get("rsi") if tech else None,
                "bb_position": tech.get("bb_position") if tech else None,
                "vol_regime": tech.get("vol_regime") if tech else None,
            }
            if tech
            else None,
            "path_summary": path_summary,
            "drawdown_analysis": drawdown_analysis,
            "risk_analysis": risk_analysis,
            "factor_analysis": factor_analysis,
            "holdings_analysis": holdings_analysis,
            "liquidity_analysis": liquidity_analysis,
            "sentiment_analysis": sentiment_analysis,
            "fund_type": fund_type,
            "latest_nav": round(float(nav.iloc[-1]), 4),
        }
        self._analysis_cache[cache_key] = result
        if len(self._analysis_cache) > self._analysis_cache_max:
            oldest_keys = list(self._analysis_cache.keys())[: len(self._analysis_cache) - self._analysis_cache_max]
            for k in oldest_keys:
                del self._analysis_cache[k]
        return result

    def _calculate_score(
        self, ar, mdd, sharpe, sortino, calmar, win_rate, tech, drawdown, risk, factor, holdings, fund_type="balanced"
    ):
        score = 0
        fund_type = fund_type or "balanced"

        # 收益能力 (25分) —— 按基金类型差异化阈值：
        # low_risk（固收）年化 5% 即接近满分；balanced 用原阈值；growth 阈值更严。
        if fund_type == "low_risk":
            if ar > 0.08:
                score += 25
            elif ar > 0.06:
                score += 23
            elif ar > 0.04:
                score += 20
            elif ar > 0.03:
                score += 16
            elif ar > 0.02:
                score += 12
            elif ar > 0:
                score += 8
            else:
                score += 3
        else:
            if ar > 0.25:
                score += 25
            elif ar > 0.20:
                score += 22
            elif ar > 0.15:
                score += 19
            elif ar > 0.10:
                score += 16
            elif ar > 0.05:
                score += 12
            elif ar > 0:
                score += 8
            else:
                score += 3

        # 风险控制 (20分) —— low_risk 基金正常回撤很小，回撤门槛收紧；
        # growth 基金回撤天然较大，门槛放宽。
        mdd_abs = abs(mdd)
        if fund_type == "low_risk":
            if mdd_abs < 0.02:
                score += 20
            elif mdd_abs < 0.04:
                score += 17
            elif mdd_abs < 0.06:
                score += 13
            elif mdd_abs < 0.10:
                score += 8
            else:
                score += 3
        elif fund_type == "growth":
            if mdd_abs < 0.15:
                score += 20
            elif mdd_abs < 0.20:
                score += 17
            elif mdd_abs < 0.30:
                score += 14
            elif mdd_abs < 0.40:
                score += 10
            elif mdd_abs < 0.50:
                score += 6
            else:
                score += 2
        else:
            if mdd_abs < 0.10:
                score += 20
            elif mdd_abs < 0.15:
                score += 17
            elif mdd_abs < 0.20:
                score += 14
            elif mdd_abs < 0.30:
                score += 10
            elif mdd_abs < 0.40:
                score += 6
            else:
                score += 2

        # 风险调整收益 (20分)
        if sharpe > 2.0:
            score += 20
        elif sharpe > 1.5:
            score += 17
        elif sharpe > 1.0:
            score += 14
        elif sharpe > 0.5:
            score += 10
        elif sharpe > 0:
            score += 6
        else:
            score += 2

        # 技术面 (15分)
        if tech:
            ts = tech["weighted_score"]
            if ts > 0.3:
                score += 15
            elif ts > 0.1:
                score += 12
            elif ts > -0.1:
                score += 9
            elif ts > -0.3:
                score += 6
            else:
                score += 3
        else:
            score += 7

        # 回调买入时机 (10分)
        if drawdown:
            ds = drawdown["entry_score"]
            score += ds * 0.1

        # 持仓质量 (10分)
        if holdings:
            if holdings["concentration_risk"] == "低":
                score += 10
            elif holdings["concentration_risk"] == "中":
                score += 7
            else:
                score += 4
        else:
            score += 5

        return min(round(score, 1), 100)

    def _get_quality_band(self, score):
        """Map composite score to an objective band — not a trade recommendation."""
        try:
            score = float(score)
        except (TypeError, ValueError):
            return "分档未知"
        if score >= 80:
            return "高分档"
        if score >= 70:
            return "中高分档"
        if score >= 60:
            return "中分档"
        if score >= 50:
            return "中低分档"
        return "低分档"

    # Backward-compatible alias; callers must not treat this as a buy/sell verdict.
    def _get_action(self, score, ar=None, mdd=None, sharpe=None, tech=None, drawdown=None):
        return self._get_quality_band(score)

    def _get_grade(self, score):
        if score >= 90:
            return "S+"
        elif score >= 85:
            return "S"
        elif score >= 80:
            return "A+"
        elif score >= 75:
            return "A"
        elif score >= 70:
            return "B+"
        elif score >= 65:
            return "B"
        elif score >= 60:
            return "C+"
        elif score >= 55:
            return "C"
        elif score >= 50:
            return "D+"
        elif score >= 45:
            return "D"
        return "F"

    def get_portfolio_action(self, score, profit_pct, tech_signal):
        """Deprecated local holding labels — return quality band only (AI decides actions)."""
        return self._get_quality_band(score)


class PortfolioAnalyzer:
    """专业持仓分析器"""

    def __init__(self):
        self.fund_analyzer = FundAnalyzer()

    def analyze_portfolio(self, holdings, total_value):
        if not holdings:
            return None

        categories = self._categorize(holdings, total_value)
        risk = self._analyze_risk(holdings, total_value)
        suggestions = self._generate_suggestions(categories, risk)

        return {
            "categories": categories,
            "risk": risk,
            "suggestions": suggestions,
        }

    def _categorize(self, holdings, total_value):
        cats = {"美股QDII": [], "A股指数": [], "A股行业": [], "债券": [], "其他": []}
        for h in holdings:
            name = h["name"]
            if any(k in name for k in ["纳斯达克", "标普", "QDII", "全球", "美国", "道琼斯"]):
                cats["美股QDII"].append(h)
            elif any(k in name for k in ["沪深", "中证", "创业板", "上证", "A股", "科技50"]):
                cats["A股指数"].append(h)
            elif any(k in name for k in ["债", "货币", "Bond", "纯债"]):
                cats["债券"].append(h)
            elif any(k in name for k in ["半导体", "新能源", "医药", "消费", "白酒", "行业", "主题"]):
                cats["A股行业"].append(h)
            else:
                cats["其他"].append(h)

        result = {}
        for cat, funds in cats.items():
            value = sum(f["amount"] for f in funds)
            pct = value / total_value * 100 if total_value > 0 else 0
            result[cat] = {"count": len(funds), "value": round(value, 2), "pct": round(pct, 1)}
        return result

    def _analyze_risk(self, holdings, total_value):
        total_profit = sum(h["profit"] for h in holdings)
        total_pct = total_profit / (total_value - total_profit) * 100 if (total_value - total_profit) > 0 else 0
        max_single = max(h["amount"] / total_value * 100 for h in holdings) if holdings and total_value > 0 else 0
        loss_count = sum(1 for h in holdings if h["profit"] < 0)

        return {
            "total_value": round(total_value, 2),
            "total_profit": round(total_profit, 2),
            "total_pct": round(total_pct, 2),
            "max_single_pct": round(max_single, 1),
            "loss_count": loss_count,
            "fund_count": len(holdings),
        }

    def _generate_suggestions(self, categories, risk):
        """Return structural facts only — no buy/sell or product recommendations.

        Judgment belongs to remote AI (今日决策单 / 持仓助理). These rows only
        restate measured percentages so the UI can show concentration facts.
        """
        facts = []
        us_pct = categories.get("美股QDII", {}).get("pct", 0)
        a_index = categories.get("A股指数", {}).get("pct", 0)
        a_sector = categories.get("A股行业", {}).get("pct", 0)
        bond_pct = categories.get("债券", {}).get("pct", 0)
        other_pct = categories.get("其他", {}).get("pct", 0)

        facts.append(
            {
                "type": "info",
                "title": "大类占比（按名称关键词粗分）",
                "detail": (
                    f"美股/QDII {us_pct:.0f}% · A股指数 {a_index:.0f}% · A股行业 {a_sector:.0f}% "
                    f"· 债券 {bond_pct:.0f}% · 其他 {other_pct:.0f}%。"
                    "分类依赖基金名称关键词，可能不准。"
                ),
                "action": "",
            }
        )
        facts.append(
            {
                "type": "info",
                "title": "集中度事实",
                "detail": (
                    f"持仓 {risk.get('fund_count', 0)} 只；最大单只占比 {risk.get('max_single_pct', 0):.0f}%；"
                    f"浮亏只数 {risk.get('loss_count', 0)}。"
                ),
                "action": "",
            }
        )
        # Optional neutral flags without product tips.
        if risk.get("max_single_pct", 0) >= 35:
            facts.append(
                {
                    "type": "warning",
                    "title": "单只占比较高（事实）",
                    "detail": f"当前最大单只约 {risk['max_single_pct']:.0f}%，组合波动可能更依赖这一只。",
                    "action": "",
                }
            )
        if us_pct >= 60:
            facts.append(
                {
                    "type": "warning",
                    "title": "海外/QDII 占比偏高（事实）",
                    "detail": f"名称识别为美股/QDII 的合计约 {us_pct:.0f}%。",
                    "action": "",
                }
            )
        return facts
