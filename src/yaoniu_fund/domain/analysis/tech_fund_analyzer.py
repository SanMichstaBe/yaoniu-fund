"""
科技基金领域分析系统
针对CPO、半导体、AI等科技赛道优化
"""

import warnings
from datetime import datetime, timedelta
from typing import Dict, List

import akshare as ak
import numpy as np
import pandas as pd

from yaoniu_fund.infrastructure.runtime.timeout import run_daemon_timeout

warnings.filterwarnings("ignore")

MARKET_DATA_TIMEOUT_SECONDS = 5


class TechFundAnalyzer:
    """科技基金专用分析器"""

    def __init__(self):
        """初始化"""
        self.risk_free_rate = 0.03
        self._cache = {}  # 缓存API调用结果
        self._cache_time = {}  # 缓存时间

        # 科技行业细分赛道
        self.tech_sectors = {
            "CPO光模块": {
                "description": "AI算力核心，光通信",
                "etf_codes": ["159519", "562870"],
                "key_stocks": ["中际旭创", "新易盛", "天孚通信"],
                "cycle": "景气上行",
                "hotness": 95,
            },
            "半导体芯片": {
                "description": "国产替代，自主可控",
                "etf_codes": ["159995", "512480"],
                "key_stocks": ["中芯国际", "北方华创", "韦尔股份"],
                "cycle": "周期底部",
                "hotness": 80,
            },
            "人工智能": {
                "description": "大模型，应用落地",
                "etf_codes": ["515070", "159819"],
                "key_stocks": ["科大讯飞", "海康威视", "中兴通讯"],
                "cycle": "景气上行",
                "hotness": 90,
            },
            "消费电子": {
                "description": "手机、VR、可穿戴",
                "etf_codes": ["562850", "159732"],
                "key_stocks": ["立讯精密", "歌尔股份", "舜宇光学"],
                "cycle": "复苏",
                "hotness": 70,
            },
            "计算机软件": {
                "description": "信创、云计算、数据要素",
                "etf_codes": ["512720", "159998"],
                "key_stocks": ["金山办公", "用友网络", "深信服"],
                "cycle": "景气上行",
                "hotness": 75,
            },
            "通信5G": {
                "description": "5G基站、物联网",
                "etf_codes": ["159812", "515050"],
                "key_stocks": ["中兴通讯", "烽火通信", "移远通信"],
                "cycle": "稳定",
                "hotness": 60,
            },
        }

    def _fetch_sector_returns(self, etf_codes, days=7):
        """获取赛道ETF近期收益率和成交量变化"""
        returns = []
        vol_increasing = False
        for code in etf_codes:
            try:
                df = ak.fund_etf_hist_em(symbol=code, period="daily", adjust="")
                if df is not None and len(df) >= days:
                    closes = df["close"].astype(float)
                    ret = (closes.iloc[-1] / closes.iloc[-days] - 1) * 100
                    returns.append(ret)
                    if len(df) >= days * 2:
                        vol_recent = df["volume"].astype(float).iloc[-days:].mean()
                        vol_prev = df["volume"].astype(float).iloc[-days * 2 : -days].mean()
                        if vol_prev > 0 and vol_recent > vol_prev * 1.1:
                            vol_increasing = True
            except Exception:
                continue
        if not returns:
            return 0, False
        return sum(returns) / len(returns), vol_increasing

    def update_sector_hotness(self):
        """根据ETF近期表现动态更新赛道热度"""
        for sector_name, info in self.tech_sectors.items():
            try:
                avg_return, vol_up = self._fetch_sector_returns(info["etf_codes"])
                hotness = 50 + avg_return * 5
                if vol_up:
                    hotness += 10
                info["hotness"] = max(0, min(100, int(hotness)))
            except Exception:
                pass

    def _extract_return_nav(self, df):
        """优先使用累计净值作为收益分析口径；没有时退回单位净值。"""
        nav_column = "累计净值" if "累计净值" in df.columns else "单位净值"
        return df[nav_column].astype(float)

    def _get_cached(self, key, func, ttl_minutes=30):
        """获取缓存数据，如果过期则重新获取"""
        from datetime import datetime

        now = datetime.now()
        if key in self._cache and key in self._cache_time:
            if now - self._cache_time[key] < timedelta(minutes=ttl_minutes):
                return self._cache[key]
        result = func()
        self._cache[key] = result
        self._cache_time[key] = now
        return result

    def _get_index_history(self, symbol: str):
        """有界读取指数历史；同一指数供情绪与价格分位共享。"""

        def _fetch():
            data, error = run_daemon_timeout(
                lambda: ak.stock_zh_index_daily(symbol=symbol),
                MARKET_DATA_TIMEOUT_SECONDS,
            )
            return {"data": data, "error": error}

        return self._get_cached("index_history_" + symbol, _fetch, 30)

    def get_market_sentiment(self) -> Dict:
        """
        获取短期市场情绪温度

        基于以下指标计算：
        1. 沪深300 20日波动率
        2. 成交量变化
        3. 均线位置
        4. 近期涨跌
        """

        def _fetch():
            try:
                # 获取沪深300数据
                source = self._get_index_history("sh000300")
                df = source.get("data")
                if source.get("error") == "请求超时":
                    return {
                        "score": 50,
                        "level": "中性",
                        "description": "市场数据请求超时，已使用中性默认值",
                        "data_available": False,
                    }
                if source.get("error"):
                    return {
                        "score": 50,
                        "level": "中性",
                        "description": f"市场数据获取失败: {str(source['error'])[:80]}",
                        "data_available": False,
                    }
                if df is None or len(df) < 20:
                    return {
                        "score": 50,
                        "level": "中性",
                        "description": "市场数据不足，已使用中性默认值",
                        "data_available": False,
                    }

                close = df["close"].astype(float)
                volume = df["volume"].astype(float)

                # 1. 波动率指标（20日）
                returns = close.pct_change().dropna()
                volatility = returns.tail(20).std() * np.sqrt(252)

                # 2. 成交量变化
                vol_ma20 = volume.rolling(20).mean().iloc[-1]
                vol_current = volume.iloc[-1]
                vol_ratio = vol_current / vol_ma20 if vol_ma20 > 0 else 1

                # 3. 价格位置（相对于20日均线）
                ma20 = close.rolling(20).mean().iloc[-1]
                price_position = (close.iloc[-1] - ma20) / ma20

                # 4. 近期涨跌
                recent_return = (close.iloc[-1] / close.iloc[-5] - 1) * 100

                # 计算短期情绪温度（0-100，低=短期偏弱，高=短期偏热）
                score = 50  # 基准

                # 波动率修正（波动大=短期风险偏好下降）
                if volatility > 0.30:
                    score -= 20
                elif volatility > 0.25:
                    score -= 10
                elif volatility < 0.15:
                    score += 10

                # 成交量修正（放量=活跃）
                if vol_ratio > 1.5:
                    score += 10
                elif vol_ratio < 0.7:
                    score -= 10

                # 价格位置修正
                if price_position > 0.03:
                    score += 15
                elif price_position > 0:
                    score += 5
                elif price_position < -0.03:
                    score -= 15
                elif price_position < 0:
                    score -= 5

                # 近期涨跌修正
                if recent_return > 3:
                    score += 10
                elif recent_return > 0:
                    score += 5
                elif recent_return < -3:
                    score -= 10
                elif recent_return < 0:
                    score -= 5

                score = max(0, min(100, score))

                # Objective sentiment band labels only — not trade advice.
                if score >= 80:
                    level = "极度偏热"
                    description = "短期情绪处于极度偏热区间（事实）"
                elif score >= 60:
                    level = "偏热"
                    description = "短期情绪处于偏热区间（事实）"
                elif score >= 40:
                    level = "中性"
                    description = "短期情绪处于中性区间（事实）"
                elif score >= 20:
                    level = "偏弱"
                    description = "短期情绪处于偏弱区间（事实）"
                else:
                    level = "极度偏弱"
                    description = "短期情绪处于极度偏弱区间（事实）"

                return {
                    "score": score,
                    "level": level,
                    "description": description,
                    "volatility": volatility,
                    "vol_ratio": vol_ratio,
                    "price_position": price_position,
                    "recent_return": recent_return,
                    "data_available": True,
                }

            except Exception as e:
                return {"score": 50, "level": "中性", "description": f"计算失败: {e}"}

        return self._get_cached("market_sentiment", _fetch, 30)

    def get_valuation_percentile(self, index_code: str = "000300", symbol: str = None) -> Dict:
        """
        获取指数价格分位

        基于价格区间估算当前市场热度；不是PE/PB估值。
        symbol 可传入完整带市场前缀的代码（如 sz399006 创业板指），用于沪市以外的指数。
        """
        full_symbol = symbol or f"sh{index_code}"

        def _fetch():
            try:
                # 获取指数数据
                source = self._get_index_history(full_symbol)
                df = source.get("data")
                if source.get("error") == "请求超时":
                    return {
                        "metric_name": "价格分位",
                        "price_percentile": 50,
                        "pe_percentile": 50,
                        "pb_percentile": 50,
                        "level": "中性",
                        "description": "市场数据请求超时，已使用中性默认值",
                        "data_available": False,
                    }
                if source.get("error"):
                    return {
                        "metric_name": "价格分位",
                        "price_percentile": 50,
                        "pe_percentile": 50,
                        "pb_percentile": 50,
                        "level": "中性",
                        "description": f"市场数据获取失败: {str(source['error'])[:80]}",
                        "data_available": False,
                    }
                if df is None or len(df) < 252:
                    return {
                        "metric_name": "价格分位",
                        "price_percentile": 50,
                        "pe_percentile": 50,
                        "pb_percentile": 50,
                        "level": "中性",
                        "description": "市场数据不足，已使用中性默认值",
                        "data_available": False,
                    }

                close = df["close"].astype(float)

                # 简化计算：基于价格位置估算市场热度，不等同于真实PE/PB估值。

                current = close.iloc[-1]

                def historical_percentile(window):
                    """当前价格在历史交易日分布中的位置，避免被单个极端高低点扭曲。"""
                    if window is None or len(window) == 0:
                        return 50
                    return (window <= current).mean() * 100

                # 1年价格范围仍保留给页面展示，但分位使用历史分布排序。
                close_1y = close.tail(252)
                high_1y = close_1y.max()
                low_1y = close_1y.min()
                price_percentile = historical_percentile(close_1y)

                # 3年数据（如果有）
                if len(close) >= 756:
                    close_3y = close.tail(756)
                    price_percentile_3y = historical_percentile(close_3y)
                else:
                    price_percentile_3y = price_percentile

                # 综合价格分位。保留旧字段名兼容现有页面。
                price_percentile = price_percentile * 0.6 + price_percentile_3y * 0.4

                # Objective percentile band labels only — not trade advice.
                if price_percentile >= 80:
                    level = "高位"
                    description = "价格分位处于高位区间（事实）"
                elif price_percentile >= 60:
                    level = "偏高"
                    description = "价格分位处于偏高区间（事实）"
                elif price_percentile >= 40:
                    level = "合理"
                    description = "价格分位处于居中区间（事实）"
                elif price_percentile >= 20:
                    level = "偏低"
                    description = "价格分位处于偏低区间（事实）"
                else:
                    level = "低位"
                    description = "价格分位处于低位区间（事实）"

                return {
                    "metric_name": "价格分位",
                    "price_percentile": round(price_percentile, 1),
                    "pe_percentile": round(price_percentile, 1),
                    "pb_percentile": round(price_percentile, 1),
                    "level": level,
                    "description": description,
                    "high_1y": high_1y,
                    "low_1y": low_1y,
                    "current": current,
                    "data_available": True,
                }

            except Exception as e:
                return {
                    "metric_name": "价格分位",
                    "price_percentile": 50,
                    "pe_percentile": 50,
                    "pb_percentile": 50,
                    "level": "中性",
                    "description": f"计算失败: {e}",
                }

        return self._get_cached("valuation_" + full_symbol, _fetch, 30)

    def analyze_tech_fund(self, fund_code: str, sector_name: str = None) -> Dict:
        """
        分析科技基金

        Args:
            fund_code: 基金代码
            sector_name: 所属赛道（可选）
        """
        import time

        df = None
        for attempt in range(3):
            try:
                if attempt > 0:
                    time.sleep(2)
                df = ak.fund_open_fund_info_em(symbol=fund_code, indicator="单位净值走势")
                break
            except Exception as e:
                if attempt == 2:
                    print(f"获取基金{fund_code}净值失败: {e}")
        try:
            if df is None or len(df) < 60:
                return None

            nav = self._extract_return_nav(df)
            returns = nav.pct_change().dropna()

            # 基础指标
            total_return = nav.iloc[-1] / nav.iloc[0] - 1
            n_years = len(nav) / 252
            annual_return = (1 + total_return) ** (1 / n_years) - 1 if n_years > 0 else 0
            annual_vol = returns.std() * np.sqrt(252)

            # 最大回撤
            cummax = nav.cummax()
            drawdown = (nav - cummax) / cummax
            max_dd = drawdown.min()

            # 夏普比率
            sharpe = (annual_return - self.risk_free_rate) / annual_vol if annual_vol > 0 else 0

            # 科技基金专用指标
            tech_metrics = self._calculate_tech_metrics(nav, returns)

            # 综合评分
            score = self._calculate_tech_score(annual_return, max_dd, sharpe, annual_vol, tech_metrics)

            # 获取市场情绪
            sentiment = self.get_market_sentiment()

            # 获取估值
            valuation = self.get_valuation_percentile()

            # 生成推荐
            recommendation = self._generate_tech_recommendation(
                score, sentiment, valuation, tech_metrics, annual_return, max_dd
            )

            return {
                "code": fund_code,
                "sector": sector_name,
                "total_score": score,
                "grade": self._get_grade(score),
                "annual_return": annual_return,
                "annual_vol": annual_vol,
                "max_drawdown": max_dd,
                "sharpe": sharpe,
                "tech_metrics": tech_metrics,
                "sentiment": sentiment,
                "valuation": valuation,
                "recommendation": recommendation,
            }

        except Exception as e:
            print(f"分析失败: {e}")
            return None

    def _calculate_tech_metrics(self, nav, returns):
        """计算科技基金专用指标"""
        # 近期动量
        if len(nav) >= 20:
            momentum_20d = nav.iloc[-1] / nav.iloc[-20] - 1
        else:
            momentum_20d = 0

        if len(nav) >= 60:
            momentum_60d = nav.iloc[-1] / nav.iloc[-60] - 1
        else:
            momentum_60d = 0

        # RSI
        if len(returns) >= 14:
            gains = returns.where(returns > 0, 0).rolling(14).mean()
            losses = abs(returns.where(returns < 0, 0)).rolling(14).mean()
            rs = gains.iloc[-1] / losses.iloc[-1] if losses.iloc[-1] != 0 else 0
            rsi = 100 - (100 / (1 + rs))
        else:
            rsi = 50

        # 波动率趋势
        if len(returns) >= 60:
            vol_recent = returns.tail(20).std()
            vol_old = returns.tail(60).head(20).std()
            vol_trend = vol_recent / vol_old if vol_old > 0 else 1
        else:
            vol_trend = 1

        # 动量得分
        momentum_score = 0
        if momentum_20d > 0.10:
            momentum_score += 40
        elif momentum_20d > 0.05:
            momentum_score += 30
        elif momentum_20d > 0:
            momentum_score += 20
        elif momentum_20d > -0.05:
            momentum_score += 10

        if 30 < rsi < 70:
            momentum_score += 30
        elif rsi < 30:
            momentum_score += 40  # 超卖反弹机会
        else:
            momentum_score += 0

        if vol_trend < 0.8:
            momentum_score += 30  # 波动率收敛，可能变盘
        elif vol_trend < 1.2:
            momentum_score += 20

        return {
            "momentum_20d": momentum_20d,
            "momentum_60d": momentum_60d,
            "rsi": rsi,
            "vol_trend": vol_trend,
            "momentum_score": momentum_score,
        }

    def _calculate_tech_score(self, annual_return, max_dd, sharpe, vol, tech_metrics):
        """科技基金评分"""
        score = 0

        # 收益能力（25分）
        if annual_return > 0.30:
            score += 25
        elif annual_return > 0.20:
            score += 22
        elif annual_return > 0.15:
            score += 18
        elif annual_return > 0.10:
            score += 14
        elif annual_return > 0.05:
            score += 10
        else:
            score += 5

        # 风险控制（25分）
        abs_dd = abs(max_dd)
        if abs_dd < 0.15:
            score += 25
        elif abs_dd < 0.25:
            score += 20
        elif abs_dd < 0.35:
            score += 15
        elif abs_dd < 0.45:
            score += 10
        else:
            score += 5

        # 夏普比率（20分）
        if sharpe > 2.0:
            score += 20
        elif sharpe > 1.5:
            score += 16
        elif sharpe > 1.0:
            score += 12
        elif sharpe > 0.5:
            score += 8
        else:
            score += 4

        # 动量指标（15分）
        score += min(15, tech_metrics["momentum_score"] // 7)

        # 科技赛道热度（15分）
        # 这个需要根据具体赛道调整
        score += 10  # 默认10分

        return score

    def _generate_tech_recommendation(self, score, sentiment, valuation, tech_metrics, annual_return, max_dd):
        """Quality-band feature tag only — never a buy/sell recommendation.

        Remote AI is the sole decision brain; this field is kept for storage/
        demo compatibility under the legacy key `recommendation.action`.
        """
        if score >= 85:
            action = "高分档（特征）"
            confidence = 0.9
        elif score >= 80:
            action = "中高分档（特征）"
            confidence = 0.8
        elif score >= 70:
            action = "中分档（特征）"
            confidence = 0.7
        elif score >= 60:
            action = "中低分档（特征）"
            confidence = 0.55
        else:
            action = "低分档（特征）"
            confidence = 0.4

        reasons = [
            f"综合评分 {score:.0f}",
            f"年化 {annual_return:.1%} / 最大回撤 {max_dd:.1%}",
            f"情绪 {sentiment.get('score', 50)} / 价格分位 {valuation.get('pe_percentile', 50)}%",
            f"RSI {tech_metrics.get('rsi', 50)}",
            "是否买卖由远程 AI 判断，本字段不是操作结论。",
        ]
        return {
            "action": action,
            "confidence": round(confidence, 2),
            "reasons": reasons,
        }

    def _get_grade(self, score):
        """获取等级"""
        if score >= 90:
            return "S (顶级)"
        elif score >= 85:
            return "A+ (优秀)"
        elif score >= 80:
            return "A (良好)"
        elif score >= 75:
            return "A- (良好)"
        elif score >= 70:
            return "B+ (中等偏上)"
        elif score >= 65:
            return "B (中等)"
        elif score >= 60:
            return "B- (中等)"
        elif score >= 55:
            return "C+ (中等偏下)"
        elif score >= 50:
            return "C (一般)"
        else:
            return "D (较差)"

    def backtest_fund(self, fund_code: str, start_date: str, end_date: str, initial_capital: float = 100000) -> Dict:
        """
        基金回测

        Args:
            fund_code: 基金代码
            start_date: 开始日期 'YYYY-MM-DD'
            end_date: 结束日期 'YYYY-MM-DD'
            initial_capital: 初始资金

        Returns:
            回测结果
        """
        import time

        df = None
        for attempt in range(3):
            try:
                if attempt > 0:
                    time.sleep(2)
                df = ak.fund_open_fund_info_em(symbol=fund_code, indicator="单位净值走势")
                break
            except Exception as e:
                if attempt == 2:
                    print(f"获取基金{fund_code}净值失败: {e}")
        try:
            if df is None or len(df) == 0:
                return None

            df["净值日期"] = pd.to_datetime(df["净值日期"])
            df = df.set_index("净值日期")

            # 筛选日期范围
            start = pd.to_datetime(start_date)
            end = pd.to_datetime(end_date)
            df = df[(df.index >= start) & (df.index <= end)]

            if len(df) < 2:
                return None

            nav = self._extract_return_nav(df)

            # 简单策略：买入持有
            shares = initial_capital / nav.iloc[0]
            final_value = shares * nav.iloc[-1]
            total_return = (final_value / initial_capital - 1) * 100

            # 计算年化收益
            days = (end - start).days
            years = max(days / 365, 0.5)
            annual_return = ((final_value / initial_capital) ** (1 / years) - 1) * 100

            # 计算最大回撤
            cummax = nav.cummax()
            max_dd = ((nav - cummax) / cummax).min() * 100

            # 计算夏普比率
            returns = nav.pct_change().dropna()
            sharpe = (returns.mean() * 252 - self.risk_free_rate) / (returns.std() * np.sqrt(252))

            return {
                "fund_code": fund_code,
                "start_date": start_date,
                "end_date": end_date,
                "initial_capital": initial_capital,
                "final_value": round(final_value, 2),
                "total_return": round(total_return, 2),
                "annual_return": round(annual_return, 2),
                "max_drawdown": round(max_dd, 2),
                "sharpe_ratio": round(sharpe, 2),
                "trading_days": len(nav),
            }

        except Exception as e:
            print(f"回测失败: {e}")
            return None

    def scan_tech_funds(self) -> List[Dict]:
        """扫描科技基金"""
        results = []

        for sector_name, sector_info in self.tech_sectors.items():
            print(f"\n扫描 {sector_name}...")

            for code in sector_info["etf_codes"]:
                result = self.analyze_tech_fund(code, sector_name)
                if result:
                    result["sector_info"] = sector_info
                    results.append(result)
                    print(f"  {code}: {result['total_score']}分 - {result['recommendation']['action']}")

        # 按评分排序
        results.sort(key=lambda x: x["total_score"], reverse=True)

        return results

    def generate_tech_report(self, results: List[Dict]) -> str:
        """生成科技基金报告"""
        # 获取市场情绪和估值
        sentiment = self.get_market_sentiment()
        valuation = self.get_valuation_percentile()

        report = []
        report.append("=" * 70)
        report.append("科技基金分析报告")
        report.append(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        report.append("=" * 70)

        # 市场情绪
        report.append("\n【市场情绪】")
        report.append(f"  短期情绪温度: {sentiment['score']}/100 ({sentiment['level']})")
        report.append(f"  市场状态: {sentiment['description']}")

        # 估值分析
        report.append("\n【估值分析】")
        report.append(f"  沪深300价格分位: {valuation['pe_percentile']}%")
        report.append(f"  价格分位水平: {valuation['level']}")
        report.append(f"  建议: {valuation['description']}")

        # 科技赛道热度
        report.append("\n【科技赛道热度】")
        for sector_name, info in self.tech_sectors.items():
            hotness = info["hotness"]
            bar = "#" * (hotness // 10) + "-" * (10 - hotness // 10)
            report.append(f"  {sector_name}: [{bar}] {hotness}%")

        # 推荐基金
        report.append("\n【推荐科技基金】")
        report.append("-" * 70)
        report.append(f"{'排名':<4} {'代码':<8} {'赛道':<10} {'评分':<6} {'年化':<8} {'回撤':<8} {'推荐'}")
        report.append("-" * 70)

        for i, r in enumerate(results[:10], 1):
            report.append(
                f"{i:<4} {r['code']:<8} {r['sector']:<10} {r['total_score']:<6} {r['annual_return']:<8.2%} {r['max_drawdown']:<8.2%} {r['recommendation']['action']}"
            )

        # 回测示例
        report.append("\n【回测示例】")
        report.append("以10万元本金回测近1年表现:")

        backtest_funds = ["159519", "159995", "515070"]  # CPO、半导体、AI
        for code in backtest_funds:
            bt = self.backtest_fund(code, "2025-06-20", "2026-06-20")
            if bt:
                report.append(
                    f"  {code}: 收益{bt['total_return']:.2f}% 年化{bt['annual_return']:.2f}% 回撤{bt['max_drawdown']:.2f}%"
                )

        report.append("\n" + "=" * 70)
        report.append("风险提示: 以上推荐仅供参考，不构成投资建议。")
        report.append("=" * 70)

        return "\n".join(report)


def main():
    analyzer = TechFundAnalyzer()

    # 扫描科技基金
    results = analyzer.scan_tech_funds()

    # 生成报告
    report = analyzer.generate_tech_report(results)

    # 保存
    import os

    os.makedirs("./reports", exist_ok=True)
    filename = f"tech_report_{datetime.now().strftime('%Y%m%d')}.txt"
    filepath = f"./reports/{filename}"

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"\n报告已保存: {filepath}")
    print(report)

    return filepath


if __name__ == "__main__":
    main()
