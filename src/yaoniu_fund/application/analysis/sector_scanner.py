"""
行业扫描模块 - 使用专业分析引擎
"""

import time
from datetime import datetime, timedelta

import akshare as ak
import pandas as pd


class SectorScanner:
    def __init__(self):
        self._fund_names = None
        self._all_funds = None
        self._fund_analyzer = None
        self._scan_cache = {}
        self._scan_cache_time = {}
        self._scan_cache_ttl = timedelta(minutes=30)

    def _get_analyzer(self):
        if self._fund_analyzer is None:
            from yaoniu_fund.domain.analysis.fund_analyzer import FundAnalyzer

            self._fund_analyzer = FundAnalyzer()
            # 预加载基金名称
            self._fund_analyzer._load_fund_names()
        return self._fund_analyzer

    def _load_all_funds(self):
        if self._all_funds is not None:
            return
        try:
            self._all_funds = ak.fund_name_em()
        except Exception:
            self._all_funds = pd.DataFrame()

    def search_funds(self, keyword):
        """按关键词搜索场外基金"""
        self._load_all_funds()
        if self._all_funds is None or self._all_funds.empty:
            return []
        mask = self._all_funds["基金简称"].str.contains(keyword, na=False)
        results = self._all_funds[mask]
        codes = results["基金代码"].tolist()
        otc_codes = [c for c in codes if not c.startswith(("15", "51", "56", "58"))]
        return otc_codes[:100]

    def scan_by_keyword(self, keyword, limit=30, pool_limit=None):
        """按关键词扫描 - 使用专业分析引擎.

        limit controls final rows. pool_limit controls how many keyword matches
        are analyzed before ranking, so the visible ranking is not locked to
        the first few search results forever.
        """
        pool_limit = max(int(pool_limit or limit), int(limit))
        cache_key = keyword + "_" + str(limit) + "_" + str(pool_limit)
        now = datetime.now()
        if cache_key in self._scan_cache:
            if now - self._scan_cache_time.get(cache_key, now) < self._scan_cache_ttl:
                return self._scan_cache[cache_key]

        codes = self.search_funds(keyword)[:pool_limit]
        analyzer = self._get_analyzer()
        results = []
        for code in codes:
            result = analyzer.analyze(code)
            if result:
                results.append(_with_scan_score(result))
            time.sleep(0.03)
        results = sorted(results, key=lambda x: x.get("scan_score", x.get("score", 0)), reverse=True)[:limit]
        self._scan_cache[cache_key] = results
        self._scan_cache_time[cache_key] = datetime.now()
        return results


def _clamp(value, low=0, high=100):
    return max(low, min(high, value))


def _num(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _with_scan_score(result):
    result = dict(result)
    sentiment = result.get("sentiment_analysis") or {}
    drawdown = result.get("drawdown_analysis") or {}
    quality_score = _num(result.get("score"), 50)
    momentum_5d = _num(sentiment.get("momentum_5d"), 0)
    momentum_20d = _num(sentiment.get("momentum_20d"), 0)
    entry_score = _num(drawdown.get("entry_score"), 50)
    tech_score = _num(result.get("tech_score"), 0)

    recent_score = _clamp(50 + momentum_5d * 500 + momentum_20d * 250)
    tech_component = _clamp(50 + tech_score * 50)
    scan_score = quality_score * 0.55 + recent_score * 0.20 + entry_score * 0.15 + tech_component * 0.10

    reasons = []
    if quality_score >= 75:
        reasons.append("长期质量靠前")
    if momentum_5d >= 0.03:
        reasons.append("近5日转强")
    elif momentum_5d <= -0.03:
        reasons.append("近5日偏弱")
    if momentum_20d >= 0.05:
        reasons.append("近20日趋势较强")
    elif momentum_20d <= -0.05:
        reasons.append("近20日承压")
    if entry_score >= 75:
        reasons.append("回调买点较好")
    elif entry_score <= 45:
        reasons.append("买点一般")
    if not reasons:
        reasons.append("综合表现中性")

    result["scan_score"] = round(scan_score, 1)
    result["momentum_5d"] = round(momentum_5d, 4)
    result["momentum_20d"] = round(momentum_20d, 4)
    result["entry_score"] = round(entry_score, 1)
    result["scan_reason"] = "，".join(reasons[:3])
    return result


SECTORS = {
    "科技": {
        "sub_sectors": {
            "人工智能": "人工智能",
            "AI算力": "算力",
            "半导体芯片": "半导体",
            "芯片设计": "芯片",
            "CPO光模块": "CPO",
            "光模块": "光模块",
            "通信5G": "5G",
            "计算机软件": "计算机",
            "信创软件": "信创",
            "数据中心": "数据中心",
            "云计算": "云计算",
            "机器人": "机器人",
            "消费电子": "电子",
            "科创50": "科创50",
            "科创100": "科创100",
            "纳斯达克科技": "纳斯达克",
            "港股科技": "港股科技",
            "全球科技": "全球科技",
        }
    },
    "新能源": {
        "sub_sectors": {
            "新能源汽车": "新能源汽车",
            "光伏": "光伏",
            "锂电池": "锂电",
            "储能": "储能",
            "风电": "风电",
        }
    },
    "医药健康": {
        "sub_sectors": {
            "创新药": "创新药",
            "医疗器械": "医疗器械",
            "中药": "中药",
            "CXO": "CXO",
            "生物医药": "生物医药",
        }
    },
    "消费": {
        "sub_sectors": {
            "白酒": "白酒",
            "食品饮料": "食品",
            "家电": "家电",
            "消费50": "消费",
            "农业": "农业",
        }
    },
    "金融": {
        "sub_sectors": {
            "银行": "银行",
            "证券": "证券",
            "保险": "保险",
            "金融科技": "金融科技",
        }
    },
    "周期资源": {
        "sub_sectors": {
            "有色金属": "有色",
            "煤炭": "煤炭",
            "钢铁": "钢铁",
            "稀土": "稀土",
        }
    },
    "宽基指数": {
        "sub_sectors": {
            "沪深300": "沪深300",
            "中证500": "中证500",
            "创业板": "创业板",
            "科创50": "科创50",
            "上证50": "上证50",
            "中证1000": "中证1000",
            "中证2000": "中证2000",
        }
    },
}
