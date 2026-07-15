"""Pure category-level portfolio rebalancing arithmetic."""


TARGET_PROFILES = {
    "稳健": {
        "A股指数": 25,
        "A股行业": 10,
        "美股QDII": 20,
        "债券": 35,
        "其他": 10,
    },
    "平衡": {
        "A股指数": 30,
        "A股行业": 15,
        "美股QDII": 25,
        "债券": 20,
        "其他": 10,
    },
    "进取": {
        "A股指数": 30,
        "A股行业": 25,
        "美股QDII": 30,
        "债券": 5,
        "其他": 10,
    },
}


def build_rebalance_plan(holdings, total_value, profile="平衡", min_trade_amount=500):
    """Return category-level rebalance suggestions."""
    target = TARGET_PROFILES.get(profile, TARGET_PROFILES["平衡"])
    current = _current_by_category(holdings)
    total_value = float(total_value or 0)

    rows = []
    for category, target_pct in target.items():
        current_value = current.get(category, 0)
        current_pct = current_value / total_value * 100 if total_value > 0 else 0
        target_value = total_value * target_pct / 100
        diff = target_value - current_value
        if abs(diff) < min_trade_amount:
            action = "维持"
        elif diff > 0:
            action = "补足"
        else:
            action = "降低"
        rows.append({
            "资产类别": category,
            "当前占比": round(current_pct, 1),
            "目标占比": round(target_pct, 1),
            "偏离": round(current_pct - target_pct, 1),
            "建议金额": round(diff, 2),
            "建议动作": action,
        })

    rows.sort(key=lambda row: abs(row["建议金额"]), reverse=True)
    summary = _summary(rows, min_trade_amount)
    return {
        "profile": profile,
        "target": target,
        "rows": rows,
        "summary": summary,
        "min_trade_amount": min_trade_amount,
    }


def _current_by_category(holdings):
    current = {}
    for holding in holdings or []:
        category = classify_fund(holding.get("name", ""))
        current[category] = current.get(category, 0) + float(holding.get("amount", 0) or 0)
    return current


def classify_fund(name):
    """配置大类分类器（5类：A股指数/A股行业/美股QDII/债券/其他）。

    用于组合再平衡的"资产配置大类"维度——粒度粗，对齐 TARGET_PROFILES 的配置口径。
    与 portfolio_risk_manager.PortfolioRiskManager._classify 是两套**有意分工**的分类器：
    本函数管"配置大类"（再平衡/资金配置），_classify 管"行业主题"（集中度/风险预算 theme 维度）。
    两者类别名和粒度不同是设计意图，不要强行合并，否则会破坏配置层与风险层的语义分离。
    """
    name = str(name or "")
    if any(key in name for key in ["纳斯达克", "标普", "QDII", "全球", "美国", "道琼斯"]):
        return "美股QDII"
    if any(key in name for key in ["债", "货币", "Bond", "纯债", "短债"]):
        return "债券"
    if any(key in name for key in ["沪深", "中证", "创业板", "上证", "A股", "宽基"]):
        return "A股指数"
    if any(key in name for key in ["半导体", "新能源", "医药", "医疗", "消费", "白酒", "行业", "主题", "科技"]):
        return "A股行业"
    return "其他"


def _summary(rows, min_trade_amount):
    actionable = [row for row in rows if abs(row["建议金额"]) >= min_trade_amount]
    if not actionable:
        return "当前大类占比接近目标（算术事实）；是否调仓由远程 AI 判断。"
    top = actionable[0]
    amount = abs(top["建议金额"])
    direction = "目标差额为正（偏少）" if top["建议金额"] > 0 else "目标差额为负（偏多）"
    return (
        top["资产类别"] + " 偏离最大，" + direction + "约 " + f"{amount:,.0f}"
        + " 元（算术事实）；是否调仓由远程 AI 判断。"
    )
