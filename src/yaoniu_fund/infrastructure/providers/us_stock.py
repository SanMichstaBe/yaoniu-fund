"""
美股 Yahoo Finance 数据获取器
基于Yahoo Finance API，无需API Key
"""

import re
import time
from collections import OrderedDict

import pandas as pd
import requests


class USStockData:
    """美股数据获取器"""

    def __init__(self):
        self._cache = OrderedDict()
        self._cache_ttl = 900
        self._cache_max = 200
        self._session = requests.Session()
        self._session.headers.update({'User-Agent': 'Mozilla/5.0'})

    def _normalize_symbol(self, symbol):
        symbol = str(symbol or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9.^=-]{1,24}", symbol):
            return ""
        return symbol

    def _get_cache(self, key):
        item = self._cache.get(key)
        if not item:
            return None
        cached_at, value = item
        if time.time() - cached_at > self._cache_ttl:
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return value

    def _set_cache(self, key, value):
        self._cache[key] = (time.time(), value)
        self._cache.move_to_end(key)
        while len(self._cache) > self._cache_max:
            self._cache.popitem(last=False)

    def get_stock_info(self, symbol):
        """获取股票实时信息"""
        symbol = self._normalize_symbol(symbol)
        if not symbol:
            return None
        cache_key = 'info_' + symbol
        cached = self._get_cache(cache_key)
        if cached is not None:
            return cached

        try:
            url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + symbol
            r = self._session.get(url, timeout=10)

            if r.status_code == 200:
                data = r.json()
                if not data.get('chart', {}).get('result'):
                    return None
                result = data['chart']['result'][0]
                meta = result.get('meta')
                if not meta:
                    return None

                info = {
                    'symbol': meta.get('symbol', symbol),
                    'price': meta.get('regularMarketPrice', 0),
                    'previous_close': meta.get('previousClose', 0),
                    'day_high': meta.get('regularMarketDayHigh', 0),
                    'day_low': meta.get('regularMarketDayLow', 0),
                    'volume': meta.get('regularMarketVolume', 0),
                    'currency': meta.get('currency', 'USD'),
                }

                # 计算涨跌幅
                if info['previous_close'] > 0:
                    info['change_pct'] = (info['price'] - info['previous_close']) / info['previous_close'] * 100
                else:
                    info['change_pct'] = 0

                self._set_cache(cache_key, info)
                return info
        except Exception:
            pass

        return None

    def get_stock_history(self, symbol, days=365):
        """获取股票历史数据"""
        symbol = self._normalize_symbol(symbol)
        if not symbol:
            return pd.DataFrame()
        cache_key = 'hist_' + symbol + '_' + str(days)
        cached = self._get_cache(cache_key)
        if cached is not None:
            return cached

        try:
            url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + symbol
            params = {'range': str(days) + 'd', 'interval': '1d'}
            r = self._session.get(url, params=params, timeout=10)

            if r.status_code == 200:
                data = r.json()
                if not data.get('chart', {}).get('result'):
                    return pd.DataFrame()
                result = data['chart']['result'][0]

                timestamps = result.get('timestamp')
                if not timestamps:
                    return pd.DataFrame()
                quotes = result.get('indicators', {}).get('quote', [{}])[0]

                df = pd.DataFrame({
                    'date': pd.to_datetime(timestamps, unit='s'),
                    'open': quotes['open'],
                    'high': quotes['high'],
                    'low': quotes['low'],
                    'close': quotes['close'],
                    'volume': quotes['volume']
                })
                df = df.dropna()

                self._set_cache(cache_key, df)
                return df
        except Exception:
            pass

        return pd.DataFrame()

    def analyze_stock(self, symbol):
        """分析单只股票"""
        info = self.get_stock_info(symbol)
        history = self.get_stock_history(symbol)

        if info is None or history.empty:
            return None

        # 计算技术指标
        closes = history['close']
        returns = closes.pct_change().dropna()

        # 动量
        if len(closes) >= 20:
            momentum_20d = (closes.iloc[-1] / closes.iloc[-20] - 1) * 100
        else:
            momentum_20d = 0

        if len(closes) >= 60:
            momentum_60d = (closes.iloc[-1] / closes.iloc[-60] - 1) * 100
        else:
            momentum_60d = 0

        # 波动率
        volatility = returns.std() * (252 ** 0.5) * 100 if len(returns) > 0 else 0

        # 夏普比率（简化版）
        annual_return = returns.mean() * 252 * 100 if len(returns) > 0 else 0
        sharpe = annual_return / volatility if volatility > 0 else 0

        # 最大回撤
        if len(closes) > 0:
            cummax = closes.cummax()
            drawdown = (closes - cummax) / cummax
            max_drawdown = drawdown.min() * 100
        else:
            max_drawdown = 0

        # 综合评分
        score = 50
        if momentum_20d > 5:
            score += 15
        elif momentum_20d > 0:
            score += 5
        elif momentum_20d < -5:
            score -= 15
        else:
            score -= 5

        if volatility < 20:
            score += 10
        elif volatility > 40:
            score -= 10

        if sharpe > 1:
            score += 10
        elif sharpe < 0:
            score -= 10

        if abs(max_drawdown) < 15:
            score += 10
        elif abs(max_drawdown) > 30:
            score -= 10

        score = max(0, min(100, score))

        return {
            'symbol': symbol,
            'name': info.get('symbol', symbol),
            'price': info.get('price', 0),
            'change_pct': info.get('change_pct', 0),
            'momentum_20d': round(momentum_20d, 2),
            'momentum_60d': round(momentum_60d, 2),
            'volatility': round(volatility, 2),
            'sharpe': round(sharpe, 2),
            'max_drawdown': round(max_drawdown, 2),
            'score': score,
        }
