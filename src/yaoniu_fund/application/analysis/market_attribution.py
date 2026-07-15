"""
Market and theme attribution for fund movement explanations.

This module intentionally focuses on index/theme context instead of realtime
news. It gives the AI assistant structured clues for "why did this fund move?"
without pretending to know events that are not in the local data.
"""

from datetime import datetime

import akshare as ak
import pandas as pd

INDEX_DEFINITIONS = [
    {"key": "shanghai", "name": "上证指数", "symbol": "sh000001", "market": "a", "themes": ["a_share", "broad"]},
    {
        "key": "csi300",
        "name": "沪深300",
        "symbol": "sh000300",
        "market": "a",
        "themes": ["a_share", "broad", "consumer", "finance"],
    },
    {
        "key": "chinext",
        "name": "创业板指",
        "symbol": "sz399006",
        "market": "a",
        "themes": ["a_share", "growth", "new_energy", "healthcare", "tech"],
    },
    {"key": "csi500", "name": "中证500", "symbol": "sh000905", "market": "a", "themes": ["a_share", "mid_small"]},
    {
        "key": "nasdaq",
        "name": "纳斯达克",
        "symbol": ".IXIC",
        "market": "us",
        "themes": ["us", "tech", "qdii", "growth"],
    },
    {"key": "sp500", "name": "标普500", "symbol": ".INX", "market": "us", "themes": ["us", "qdii", "broad"]},
    {"key": "hangseng", "name": "恒生指数", "symbol": "HSI", "market": "hk", "themes": ["hk", "qdii", "broad"]},
]


THEME_RULES = [
    (
        "tech",
        "科技成长",
        ["科技", "人工智能", "AI", "芯片", "半导体", "计算机", "软件", "通信", "互联网", "电子", "CPO", "云计算"],
    ),
    ("new_energy", "新能源", ["新能源", "光伏", "电池", "锂电", "储能", "电动车", "碳中和"]),
    ("healthcare", "医药医疗", ["医药", "医疗", "生物", "创新药", "健康"]),
    ("consumer", "消费", ["消费", "白酒", "食品", "饮料", "家电"]),
    ("finance", "金融", ["金融", "银行", "证券", "保险"]),
    ("cycle", "周期资源", ["资源", "有色", "煤炭", "钢铁", "化工", "能源", "原油"]),
    ("qdii", "海外/QDII", ["QDII", "全球", "海外", "美国", "纳斯达克", "标普", "道琼斯", "恒生", "港股"]),
    ("broad", "宽基指数", ["沪深", "中证", "上证", "创业板", "宽基", "指数"]),
    ("bond", "债券", ["债", "固收", "货币", "短融"]),
]


def get_market_attribution(
    fund_name, fund_code="", holding=None, fetcher=None, holdings_analysis=None, market_fund_flow=None, nav_date=None
):
    """Return a structured attribution summary for one fund."""
    fund_name = str(fund_name or "")
    holding = holding or {}
    holding_attribution = build_holding_attribution(holdings_analysis)
    themes = merge_themes(infer_fund_themes(fund_name), holding_attribution.get("themes", []))
    snapshots = get_index_snapshots(fetcher=fetcher, nav_date=nav_date)
    relevant = select_relevant_indices(themes, snapshots)
    daily_change = _to_float(holding.get("daily_profit_pct"))
    summary = build_attribution_summary(fund_name, themes, relevant, daily_change, holding_attribution)

    # Optional market-level capital flow as a review factor (caller fetches it on opt-in).
    if market_fund_flow and market_fund_flow.get("available") and market_fund_flow.get("headline"):
        summary += " 资金面：" + market_fund_flow["headline"]

    aligned = bool(nav_date) and any(s.get("aligned_to_nav_date") for s in snapshots.values())
    return {
        "fund_code": str(fund_code or holding.get("code", "")),
        "fund_name": fund_name,
        "themes": themes,
        "holding_attribution": holding_attribution,
        "relevant_indices": relevant,
        "daily_profit_pct": round(daily_change, 2),
        "market_fund_flow": market_fund_flow or {},
        "summary": summary,
        "nav_date": nav_date or "",
        "aligned_to_nav_date": aligned,
        "data_scope": "归因基于主要市场指数、基金名称主题映射和公开重仓股信息；资金面为可选的大盘主力资金流参考；未包含实时新闻、政策事件或盘中行情。",
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def infer_fund_themes(fund_name):
    text = str(fund_name or "").upper()
    themes = []
    for key, label, keywords in THEME_RULES:
        if any(keyword.upper() in text for keyword in keywords):
            themes.append({"key": key, "label": label})
    if not themes:
        themes.append({"key": "broad", "label": "宽基/其他"})
    return themes[:3]


def build_holding_attribution(holdings_analysis):
    holdings_analysis = holdings_analysis or {}
    if not holdings_analysis:
        return {
            "available": False,
            "summary": "",
            "themes": [],
            "top_industries": [],
            "top_holdings": [],
            "top10_pct": 0,
            "concentration": "",
            "report_period": "",
            "report_date": "",
            "stale": False,
        }

    industry_pct = holdings_analysis.get("industry_pct") or {}
    top_industries = [
        {"industry": str(name), "pct": round(_to_float(pct), 2)}
        for name, pct in sorted(industry_pct.items(), key=lambda item: _to_float(item[1]), reverse=True)
        if _to_float(pct) > 0
    ][:3]
    top_holdings = [
        {
            "code": str(item.get("code", "")),
            "name": str(item.get("name", "")),
            "pct": round(_to_float(item.get("pct")), 2),
        }
        for item in (holdings_analysis.get("top5") or [])[:5]
    ]
    themes = [_theme_from_industry(item["industry"]) for item in top_industries]
    themes = [item for item in themes if item]
    report_period = str(holdings_analysis.get("report_period", "") or "")
    report_date = str(holdings_analysis.get("report_date", "") or "")
    # 重仓数据来自季报，披露滞后 45-90 天；超过 120 天视为偏旧。
    stale = _is_report_stale(report_date)
    summary = build_holding_summary(holdings_analysis, top_industries, top_holdings)
    theme_hints = []
    try:
        from yaoniu_fund.application.fact_pack import _theme_hints_from_exposure

        theme_hints = _theme_hints_from_exposure(top_holdings, top_industries) or []
    except Exception:
        theme_hints = [t.get("label") for t in themes if t.get("label")]
    return {
        "available": bool(top_industries or top_holdings),
        "summary": summary,
        "themes": themes,
        "theme_hints": theme_hints,
        "top_industries": top_industries,
        "top_holdings": top_holdings,
        "top10_pct": round(_to_float(holdings_analysis.get("top10_pct")), 2),
        "concentration": str(holdings_analysis.get("concentration", "")),
        "report_period": report_period,
        "report_date": report_date,
        "stale": stale,
        "note": "公开季报重仓；stale=true 时勿当今日精确仓位。",
    }


def build_holding_summary(holdings_analysis, top_industries, top_holdings):
    if not top_industries and not top_holdings:
        return ""
    parts = []
    if top_industries:
        parts.append(
            "重仓行业以"
            + "、".join(item["industry"] + " " + str(item["pct"]) + "%" for item in top_industries[:2])
            + "为主"
        )
    if top_holdings:
        parts.append("前几大持仓包括" + "、".join(item["name"] for item in top_holdings[:3] if item.get("name")))
    if holdings_analysis.get("top10_pct"):
        parts.append("前10大持仓占净值约" + str(round(_to_float(holdings_analysis.get("top10_pct")), 2)) + "%")
    return "；".join(part for part in parts if part) + "。"


def merge_themes(name_themes, holding_themes):
    merged = []
    seen = set()
    for theme in (holding_themes or []) + (name_themes or []):
        key = theme.get("key")
        if not key or key in seen:
            continue
        merged.append(theme)
        seen.add(key)
    return merged[:3] or [{"key": "broad", "label": "宽基/其他"}]


def get_index_snapshots(fetcher=None, nav_date=None):
    fetcher = fetcher or _fetch_index_history
    snapshots = {}
    for item in INDEX_DEFINITIONS:
        df = None
        try:
            df = fetcher(item["symbol"], item["market"])
        except Exception:
            df = None
        snapshots[item["key"]] = _snapshot_from_history(item, df, nav_date=nav_date)
    return snapshots


def select_relevant_indices(themes, snapshots):
    theme_keys = {theme.get("key") for theme in themes or []}
    selected = []
    for definition in INDEX_DEFINITIONS:
        if theme_keys.intersection(set(definition.get("themes", []))):
            snap = dict(snapshots.get(definition["key"], {}))
            if snap:
                selected.append(snap)

    if not selected:
        for key in ["csi300", "chinext", "nasdaq"]:
            if key in snapshots:
                selected.append(dict(snapshots[key]))

    selected.sort(key=lambda item: abs(_to_float(item.get("change_5d_pct"))), reverse=True)
    return selected[:4]


def build_attribution_summary(fund_name, themes, relevant_indices, daily_change=0, holding_attribution=None):
    theme_text = "、".join(theme.get("label", "") for theme in themes or [] if theme.get("label")) or "宽基/其他"
    holding_attribution = holding_attribution or {}
    usable = [item for item in relevant_indices or [] if item.get("available")]
    if not usable:
        if holding_attribution.get("summary"):
            return (
                str(fund_name or "这只基金")
                + " 暂无可用指数归因数据，但公开重仓显示："
                + holding_attribution.get("summary")
                + " 当前仍需结合基金自身净值和组合风险复盘。"
            )
        return str(fund_name or "这只基金") + " 暂无可用指数归因数据，当前只能结合基金自身净值和组合风险复盘。"

    leader = usable[0]
    direction = "上涨" if daily_change > 0 else ("下跌" if daily_change < 0 else "波动")
    driver_direction = "偏强" if _to_float(leader.get("change_5d_pct")) >= 0 else "偏弱"
    holding_text = ""
    if holding_attribution.get("summary"):
        staleness = _staleness_note(holding_attribution)
        holding_text = "；公开重仓线索显示：" + holding_attribution.get("summary").rstrip("。")
        if staleness:
            holding_text += "（注：重仓为" + staleness + "，可能与当前实际持仓偏离）"
    return (
        str(fund_name or "这只基金")
        + " 近期"
        + direction
        + "更可能与「"
        + theme_text
        + "」主题和 "
        + leader.get("name", "相关指数")
        + " 近5日"
        + driver_direction
        + holding_text
        + "有关；这属于市场/行业层面的辅助归因，不等同于实时新闻解释。"
    )


def _theme_from_industry(industry):
    mapping = {
        "科技": {"key": "tech", "label": "科技成长"},
        "消费": {"key": "consumer", "label": "消费"},
        "金融": {"key": "finance", "label": "金融"},
        "医药": {"key": "healthcare", "label": "医药医疗"},
        "能源": {"key": "cycle", "label": "周期资源"},
    }
    return mapping.get(str(industry or ""))


def _fetch_index_history(symbol, market):
    if market == "a":
        return ak.stock_zh_index_daily(symbol=symbol)
    if market == "hk":
        return ak.stock_hk_index_daily_sina(symbol=symbol)
    return ak.index_us_stock_sina(symbol=symbol)


def _snapshot_from_history(definition, df, nav_date=None):
    result = {
        "key": definition["key"],
        "name": definition["name"],
        "available": False,
        "change_1d_pct": 0,
        "change_5d_pct": 0,
        "change_20d_pct": 0,
        "aligned_to_nav_date": False,
    }
    if df is None or len(df) < 2 or "close" not in df:
        return result
    try:
        closes = df["close"].astype(float)
        # 按基金净值日对齐：若指数历史带 date 列且传入 nav_date，
        # 则截取到 ≤ nav_date 的最后一条交易日，避免周五净值 vs 周二指数快照错位。
        if nav_date and "date" in df.columns:
            dates = pd.to_datetime(df["date"], errors="coerce")
            nav_ts = pd.to_datetime(nav_date, errors="coerce")
            if nav_ts is not pd.NaT:
                mask = dates <= nav_ts
                if mask.any():
                    closes = closes[mask].reset_index(drop=True)
                    result["aligned_to_nav_date"] = True
        if len(closes) < 2:
            return result
        result.update(
            {
                "available": True,
                "price": round(float(closes.iloc[-1]), 2),
                "change_1d_pct": _pct_change(closes, 1),
                "change_5d_pct": _pct_change(closes, 5),
                "change_20d_pct": _pct_change(closes, 20),
            }
        )
    except Exception:
        pass
    return result


def _pct_change(closes, days):
    if closes is None or len(closes) <= days:
        return 0
    prev = float(closes.iloc[-days - 1])
    current = float(closes.iloc[-1])
    if prev == 0:
        return 0
    return round((current - prev) / prev * 100, 2)


def _to_float(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _is_report_stale(report_date):
    """季报报告期距今超过 120 天视为偏旧。

    Returns True/False when parseable; None when missing/invalid (unknown ≠ fresh).
    """
    if not report_date:
        return None
    try:
        rd = datetime.strptime(str(report_date)[:10], "%Y-%m-%d")
    except Exception:
        return None
    return (datetime.now() - rd).days > 120


def _staleness_note(holding_attribution):
    """生成重仓时效说明；无报告期或仍新鲜时返回空串。"""
    period = str(holding_attribution.get("report_period", "") or "")
    report_date = str(holding_attribution.get("report_date", "") or "")
    if not report_date:
        return period if period else ""
    stale = holding_attribution.get("stale")
    if stale:
        days = (datetime.now() - datetime.strptime(report_date, "%Y-%m-%d")).days
        return f"{period}数据，已距今约{days}天" if period else f"已距今约{days}天"
    return period if period else ""
