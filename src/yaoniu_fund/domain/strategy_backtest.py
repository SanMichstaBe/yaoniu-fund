"""
Personal strategy domain backtest.

Replays a take-profit rule on top of dollar-cost averaging against a fund's
historical NAV, and compares it with plain DCA, so the user can see whether
their selling rule would have helped on past paths. Reuses dca_backtester for
NAV fetching and date selection; the rule simulation itself takes a NAV frame
so it is testable without network. Past paths only — not a return promise.
"""

from datetime import date, datetime

from yaoniu_fund.domain.dca_backtester import (
    _fetch_nav,
    _prepare_nav,
    _select_investment_dates,
    run_dca_backtest,
)


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _parse_backtest_date(value):
    if isinstance(value, date):
        return date(value.year, value.month, value.day)
    text = str(value if value is not None else "").strip()
    return datetime.strptime(text, "%Y-%m-%d").date()


def run_take_profit_backtest(
    fund_code,
    amount,
    start_date,
    end_date=None,
    frequency="monthly",
    take_profit_pct=30.0,
    trim_ratio=0.3,
    nav_df=None,
):
    fund_code = str(fund_code or "").strip()
    amount = _to_float(amount)
    take_profit_pct = _to_float(take_profit_pct, 30.0)
    trim_ratio = min(0.9, max(0.1, _to_float(trim_ratio, 0.3)))
    if not fund_code and nav_df is None:
        return {"ok": False, "error": "请输入基金代码"}
    if amount <= 0:
        return {"ok": False, "error": "定投金额需要大于0"}

    try:
        start_value = _parse_backtest_date(start_date)
        end_value = date.today() if end_date is None else _parse_backtest_date(end_date)
    except (TypeError, ValueError):
        return {"ok": False, "error": "回测日期无效"}
    if start_value > end_value:
        return {"ok": False, "error": "回测开始日期不能晚于结束日期"}

    normalized_start = start_value.isoformat()
    normalized_end = end_value.isoformat()

    df = nav_df.copy() if nav_df is not None else _fetch_nav(fund_code)
    df = _prepare_nav(df, normalized_start, normalized_end)
    if df.empty or len(df) < 2:
        return {"ok": False, "error": "可用历史净值不足，无法模拟"}

    invest_dates = {d.strftime("%Y-%m-%d") for d in _select_investment_dates(df, frequency)}
    if not invest_dates:
        return {"ok": False, "error": "区间内没有可用定投日期"}

    shares = 0.0
    invested = 0.0
    realized = 0.0
    trims = []
    armed = True  # ready to trim once profit crosses the line again

    for _, row in df.iterrows():
        date_text = row["date"].strftime("%Y-%m-%d")
        nav = _to_float(row["nav"])
        if nav <= 0:
            continue
        if date_text in invest_dates:
            shares += amount / nav
            invested += amount

        if invested <= 0 or shares <= 0:
            continue
        value = shares * nav
        profit_pct = (value - invested) / invested * 100
        if armed and profit_pct >= take_profit_pct:
            trimmed_shares = shares * trim_ratio
            realized += trimmed_shares * nav
            shares -= trimmed_shares
            trims.append({"date": date_text, "nav": round(nav, 4),
                          "profit_pct": round(profit_pct, 2), "cash": round(trimmed_shares * nav)})
            armed = False
        elif not armed and profit_pct < take_profit_pct * 0.6:
            armed = True  # re-arm only after profit pulls back meaningfully

    final_nav = _to_float(df.iloc[-1]["nav"])
    rule_value = realized + shares * final_nav
    rule_profit_pct = (rule_value - invested) / invested * 100 if invested > 0 else 0

    baseline = run_dca_backtest(
        fund_code or "x",
        amount,
        normalized_start,
        normalized_end,
        frequency,
        nav_df=df,
    )
    baseline_value = _to_float(baseline.get("final_value")) if baseline.get("ok") else 0
    baseline_profit_pct = _to_float(baseline.get("total_return_pct")) if baseline.get("ok") else 0

    return {
        "ok": True,
        "take_profit_pct": take_profit_pct,
        "trim_ratio": round(trim_ratio, 2),
        "invested": round(invested),
        "rule": {
            "final_value": round(rule_value),
            "profit_pct": round(rule_profit_pct, 2),
            "realized": round(realized),
            "remaining_value": round(shares * final_nav),
            "trims": trims,
        },
        "baseline_dca": {
            "final_value": round(baseline_value),
            "profit_pct": round(baseline_profit_pct, 2),
        },
        "advantage_pp": round(rule_profit_pct - baseline_profit_pct, 2),
        "data_scope": "历史情景模拟仅说明过去路径，未计申赎费用、分红再投资和确认延迟，不代表未来收益。",
    }
