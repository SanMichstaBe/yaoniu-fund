"""
应用层估值追踪模块
存储历史估值数据，提供趋势分析
"""

import math
from datetime import datetime, timedelta
from functools import wraps

from yaoniu_fund.infrastructure.storage.json_store import (
    DataFileError,
    load_json_file,
    process_file_lock,
    save_json_file,
)


def _valuation_write_locked(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with process_file_lock(self.data_file):
            self.data = self._load_data()
            return method(self, *args, **kwargs)
    return wrapped


def _normalize_target_percentile(value):
    if isinstance(value, bool):
        raise ValueError("目标价格分位必须是 0 到 100 之间的有限数字")
    try:
        normalized = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("目标价格分位必须是 0 到 100 之间的有限数字") from exc
    if not math.isfinite(normalized) or not 0 <= normalized <= 100:
        raise ValueError("目标价格分位必须是 0 到 100 之间的有限数字")
    return normalized


class ValuationTracker:
    """估值追踪器"""

    def __init__(self, data_file='valuation_history.json'):
        self.data_file = data_file
        self.data = self._load_data()

    def _load_data(self):
        data = load_json_file(
            self.data_file,
            {'market': [], 'funds': {}, 'watch_meta': {}},
            strict=True,
        )
        if isinstance(data, dict):
            data.setdefault('market', [])
            data.setdefault('funds', {})
            data.setdefault('watch_meta', {})
            if (
                isinstance(data['market'], list)
                and isinstance(data['funds'], dict)
                and isinstance(data['watch_meta'], dict)
            ):
                return data
        raise DataFileError(self.data_file, "估值历史结构无效")

    def _save_data(self):
        save_json_file(self.data_file, self.data)

    @_valuation_write_locked
    def record_market_valuation(self, score, level, pe_percentile, sentiment_level):
        """记录市场估值（每天只记录一次）"""
        today = datetime.now().strftime('%Y-%m-%d')
        # 检查今天是否已记录
        for r in self.data['market']:
            if r['date'].startswith(today):
                # 更新今天的记录
                r['score'] = score
                r['level'] = level
                r['pe_percentile'] = pe_percentile
                r['sentiment_level'] = sentiment_level
                self._save_data()
                return

        record = {
            'date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'score': score,
            'level': level,
            'pe_percentile': pe_percentile,
            'sentiment_level': sentiment_level,
        }
        self.data['market'].append(record)
        # 只保留最近90天
        self.data['market'] = self.data['market'][-90:]
        self._save_data()

    @_valuation_write_locked
    def record_fund_valuation(self, fund_code, score, action, drawdown, metadata=None):
        """记录基金估值（每天只记录一次）"""
        fund_code = str(fund_code).strip()
        if fund_code not in self.data['funds']:
            self.data['funds'][fund_code] = []
        self._update_watch_meta(fund_code, metadata)

        today = datetime.now().strftime('%Y-%m-%d')
        # 检查今天是否已记录
        for r in self.data['funds'][fund_code]:
            if r['date'].startswith(today):
                r['score'] = score
                r['action'] = action
                r['drawdown'] = drawdown
                self._save_data()
                return

        record = {
            'date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'score': score,
            'action': action,
            'drawdown': drawdown,
        }
        self.data['funds'][fund_code].append(record)
        # 只保留最近30条
        self.data['funds'][fund_code] = self.data['funds'][fund_code][-30:]
        self._save_data()

    @_valuation_write_locked
    def update_watch_meta(self, fund_code, metadata):
        self._update_watch_meta(str(fund_code).strip(), metadata)
        self._save_data()

    def list_watch_items(self):
        """Personal observation list (codes + meta only, no ranking scores)."""
        self.data = self._load_data()
        items = []
        funds = self.data.get("funds") or {}
        meta_map = self.data.get("watch_meta") or {}
        codes = set(meta_map.keys()) | set(funds.keys())
        for code in sorted(codes):
            meta = meta_map.get(code) or {}
            history = funds.get(code) or []
            latest = history[-1] if history else {}
            items.append({
                "code": str(code),
                "name": meta.get("name") or str(code),
                "reason": meta.get("reason") or "",
                "note": meta.get("note") or "",
                "target_percentile": meta.get("target_percentile"),
                "max_drawdown": latest.get("drawdown"),
                "updated_at": meta.get("updated_at") or (latest.get("date") or "")[:10],
                "sources": ["观察列表"],
            })
        return items

    @_valuation_write_locked
    def add_watch_code(
        self,
        fund_code,
        name="",
        reason="个人观察",
        note="",
        target_percentile=None,
    ):
        """Add/update a fund on the personal watchlist without local scores."""
        code = str(fund_code or "").strip()
        if not code:
            return False
        metadata = {
            "name": name or code,
            "reason": reason or "个人观察",
            "note": note or "",
        }
        if target_percentile is not None:
            metadata["target_percentile"] = _normalize_target_percentile(target_percentile)
        self._update_watch_meta(code, metadata)
        # Ensure fund key exists so list_watch_items keeps it even without valuation rows.
        self.data.setdefault("funds", {})
        self.data["funds"].setdefault(code, self.data["funds"].get(code) or [])
        self._save_data()
        return True

    @_valuation_write_locked
    def remove_watched_fund(self, fund_code):
        fund_code = str(fund_code).strip()
        removed = False
        if fund_code in self.data.get('funds', {}):
            del self.data['funds'][fund_code]
            removed = True
        if fund_code in self.data.get('watch_meta', {}):
            del self.data['watch_meta'][fund_code]
            removed = True
        if removed:
            self._save_data()
        return removed

    def _update_watch_meta(self, fund_code, metadata):
        if not metadata:
            return
        self.data.setdefault('watch_meta', {})
        existing = self.data['watch_meta'].get(fund_code, {})
        next_meta = dict(existing)
        for key in ['name', 'reason', 'target_percentile', 'note']:
            if key in metadata and metadata.get(key) not in [None, '']:
                next_meta[key] = metadata.get(key)
        next_meta.setdefault('created_at', datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        next_meta['updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.data['watch_meta'][fund_code] = next_meta

    def get_market_history(self, days=30):
        """获取市场估值历史"""
        cutoff = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
        return [r for r in self.data['market'] if r['date'] >= cutoff]

    def get_fund_history(self, fund_code, limit=10):
        """获取基金估值历史"""
        return self.data['funds'].get(fund_code, [])[-limit:]

    def get_market_trend(self):
        """获取市场趋势"""
        history = self.get_market_history(30)
        if len(history) < 2:
            return {'trend': '数据不足', 'change': 0}

        recent = history[-1]['score']
        earlier = history[0]['score']
        change = recent - earlier

        if change > 10:
            trend = '情绪升温'
        elif change > 0:
            trend = '情绪偏暖'
        elif change > -10:
            trend = '情绪偏冷'
        else:
            trend = '情绪降温'

        return {
            'trend': trend,
            'change': round(change, 1),
            'latest': recent,
            'earlier': earlier,
        }

    def get_fund_trend(self, fund_code):
        """Ledger trend from recorded drawdown path (not a quality-score engine)."""
        history = self.get_fund_history(fund_code, 5)
        if len(history) < 2:
            return {'trend': '数据不足', 'score_change': 0, 'drawdown_change': 0}

        def _num(row, key):
            try:
                val = row.get(key)
                if val is None:
                    return None
                return float(val)
            except (TypeError, ValueError):
                return None

        # Prefer drawdown path; fall back to legacy score field if present.
        recent_dd = _num(history[-1], 'drawdown')
        earlier_dd = _num(history[0], 'drawdown')
        if recent_dd is not None and earlier_dd is not None:
            change = recent_dd - earlier_dd
            if change > 0.02:
                trend = '回撤加深'
            elif change < -0.02:
                trend = '回撤收敛'
            else:
                trend = '回撤大致平稳'
            return {
                'trend': trend,
                'drawdown_change': round(change, 4),
                'score_change': 0,
                'latest_score': None,
                'latest_drawdown': recent_dd,
            }

        recent = _num(history[-1], 'score')
        earlier = _num(history[0], 'score')
        if recent is None or earlier is None:
            return {'trend': '数据不足', 'score_change': 0, 'drawdown_change': 0}
        change = recent - earlier
        if change > 5:
            trend = '历史评分上升（遗留字段）'
        elif change > 0:
            trend = '历史评分小升（遗留字段）'
        elif change > -5:
            trend = '历史评分小降（遗留字段）'
        else:
            trend = '历史评分下降（遗留字段）'
        return {
            'trend': trend,
            'score_change': round(change, 1),
            'drawdown_change': 0,
            'latest_score': recent,
        }
