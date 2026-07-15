"""
Historical DCA scenario domain simulator.

This module simulates fixed-amount investments on historical fund NAV data. It
is intended for review and planning, not for predicting future returns.
"""

from datetime import datetime

import akshare as ak
import pandas as pd

DATA_SCOPE = (
    "历史定投情景模拟基于基金历史单位净值，按可用净值日近似执行；"
    "未考虑申购费、赎回费、分红再投资、限购、交易确认延迟、税费或盘中价格。"
)


FREQUENCY_LABELS = {
    "monthly": "每月",
    "weekly": "每周",
    "daily": "每日",
}


def run_dca_backtest(
    fund_code,
    amount,
    start_date,
    end_date=None,
    frequency="monthly",
    nav_df=None,
):
    fund_code = str(fund_code or "").strip()
    amount = _to_float(amount)
    frequency = frequency if frequency in FREQUENCY_LABELS else "monthly"
    end_date = end_date or datetime.now().strftime("%Y-%m-%d")

    if not fund_code:
        return {"ok": False, "error": "请输入基金代码"}
    if amount <= 0:
        return {"ok": False, "error": "定投金额需要大于0"}

    df = nav_df.copy() if nav_df is not None else _fetch_nav(fund_code)
    df = _prepare_nav(df, start_date, end_date)
    if df.empty or len(df) < 2:
        return {"ok": False, "error": "可用历史净值不足，无法模拟"}

    invest_dates = _select_investment_dates(df, frequency)
    if not invest_dates:
        return {"ok": False, "error": "区间内没有可用定投日期"}

    invest_date_set = {date.strftime("%Y-%m-%d") for date in invest_dates}
    total_shares = 0.0
    total_invested = 0.0
    records = []
    transactions = []

    for _, row in df.iterrows():
        date_text = row["date"].strftime("%Y-%m-%d")
        nav = _to_float(row["nav"])
        invested_today = 0.0
        shares_today = 0.0
        if date_text in invest_date_set and nav > 0:
            invested_today = amount
            shares_today = amount / nav
            total_invested += invested_today
            total_shares += shares_today
            transactions.append({
                "date": date_text,
                "nav": round(nav, 4),
                "amount": round(invested_today, 2),
                "shares": round(shares_today, 4),
            })

        value = total_shares * nav
        records.append({
            "date": date_text,
            "nav": round(nav, 4),
            "invested": round(total_invested, 2),
            "value": round(value, 2),
            "profit": round(value - total_invested, 2),
            "invested_today": round(invested_today, 2),
        })

    if total_invested <= 0 or not records:
        return {"ok": False, "error": "没有形成有效投入记录"}

    final_value = records[-1]["value"]
    total_profit = final_value - total_invested
    total_return_pct = total_profit / total_invested * 100 if total_invested > 0 else 0
    max_drawdown_pct = _max_drawdown([record["value"] for record in records])
    start_nav = _to_float(df.iloc[0]["nav"])
    end_nav = _to_float(df.iloc[-1]["nav"])
    lump_sum_value = total_invested / start_nav * end_nav if start_nav > 0 else 0
    lump_sum_return_pct = (lump_sum_value / total_invested - 1) * 100 if total_invested > 0 else 0

    return {
        "ok": True,
        "fund_code": fund_code,
        "frequency": frequency,
        "frequency_label": FREQUENCY_LABELS.get(frequency, "每月"),
        "amount": round(amount, 2),
        "start_date": df.iloc[0]["date"].strftime("%Y-%m-%d"),
        "end_date": df.iloc[-1]["date"].strftime("%Y-%m-%d"),
        "investment_count": len(transactions),
        "total_invested": round(total_invested, 2),
        "final_value": round(final_value, 2),
        "total_profit": round(total_profit, 2),
        "total_return_pct": round(total_return_pct, 2),
        "max_drawdown_pct": round(max_drawdown_pct, 2),
        "lump_sum_value": round(lump_sum_value, 2),
        "lump_sum_return_pct": round(lump_sum_return_pct, 2),
        "lump_sum_excess_pct": round(lump_sum_return_pct - total_return_pct, 2),
        "transactions": transactions,
        "series": records,
        "data_scope": DATA_SCOPE,
    }


def _fetch_nav(fund_code):
    import time
    for attempt in range(3):
        try:
            if attempt > 0:
                time.sleep(2)
            return ak.fund_open_fund_info_em(symbol=fund_code, indicator="单位净值走势")
        except Exception as e:
            if attempt == 2:
                print(f"获取基金{fund_code}净值失败: {e}")
    return None


def _prepare_nav(df, start_date, end_date):
    if df is None or df.empty:
        return pd.DataFrame(columns=["date", "nav"])

    date_col = _find_column(df, ["净值日期", "日期", "date"])
    nav_col = _find_column(df, ["累计净值", "单位净值", "nav", "净值"])
    if date_col is None or nav_col is None:
        return pd.DataFrame(columns=["date", "nav"])

    result = pd.DataFrame({
        "date": pd.to_datetime(df[date_col], errors="coerce"),
        "nav": pd.to_numeric(df[nav_col], errors="coerce"),
    }).dropna()
    start = pd.to_datetime(start_date)
    end = pd.to_datetime(end_date)
    result = result[(result["date"] >= start) & (result["date"] <= end)]
    result = result.sort_values("date").drop_duplicates("date", keep="last")
    return result.reset_index(drop=True)


def _select_investment_dates(df, frequency):
    if df.empty:
        return []
    if frequency == "daily":
        return list(df["date"])
    period = "W" if frequency == "weekly" else "M"
    grouped = df.groupby(df["date"].dt.to_period(period), sort=True)
    return [group.iloc[0]["date"] for _, group in grouped]


def _max_drawdown(values):
    peak = 0.0
    max_dd = 0.0
    for raw_value in values:
        value = _to_float(raw_value)
        if value <= 0:
            continue
        peak = max(peak, value)
        if peak > 0:
            max_dd = min(max_dd, (value - peak) / peak * 100)
    return -max_dd


def _find_column(df, candidates):
    normalized = {str(col).strip().lower(): col for col in df.columns}
    for candidate in candidates:
        key = candidate.lower()
        if key in normalized:
            return normalized[key]
    for col in df.columns:
        text = str(col).strip().lower()
        if any(candidate.lower() in text for candidate in candidates):
            return col
    return None


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
