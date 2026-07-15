"""
Application-level local data governance checks for the personal release.

Read-only inspection over JSON data, backups and cache files. It does not
repair or delete anything; the UI shows findings for the user to decide.
"""

import json
from datetime import datetime

from yaoniu_fund.infrastructure.storage.backup import ALLOWED_FILES, CONFIG_FILES, PERSONAL_DATA_FILES
from yaoniu_fund.infrastructure.storage.paths import resolve_data_dir

IMPORTANT_FILES = [
    "portfolio.json",
    "pending_orders.json",
    "decision_action_history.json",
    "portfolio_snapshot_history.json",
    "ai_decision_plans.json",
    "news_fetch_status.json",
]

BACKUP_RELEVANT_FILES = [
    "portfolio.json",
    "pending_orders.json",
    "analysis_history.json",
    "ai_decision_plans.json",
    "decision_action_history.json",
    "review_workflow_history.json",
    "portfolio_snapshot_history.json",
]


def inspect_local_data(base_dir="."):
    base = resolve_data_dir(base_dir)
    file_rows = []
    issues = []
    present = 0
    invalid = 0
    for filename in ALLOWED_FILES:
        path = base / filename
        row = _inspect_json_file(path, filename)
        if row["状态"] == "存在":
            present += 1
        if row["状态"] == "损坏":
            invalid += 1
            issues.append(_issue("高", filename, "JSON 无法读取，请先备份再人工确认。"))
        file_rows.append(row)

    portfolio = _load_json(base / "portfolio.json", [])
    pending = _load_json(base / "pending_orders.json", [])
    issues.extend(_portfolio_issues(portfolio))
    issues.extend(_pending_issues(pending))
    backup_summary = _backup_summary(base / "local_backups")
    cache_summary = _cache_summary(base)
    if not backup_summary["latest_backup"] and _has_backup_relevant_data(base):
        issues.append(_issue("中", "local_backups", "暂无恢复前自动备份；首次恢复前系统会自动生成。"))

    high = sum(1 for item in issues if item["级别"] == "高")
    medium = sum(1 for item in issues if item["级别"] == "中")
    tone = "warning" if high or medium else "good"
    headline = (
        "发现 " + str(high) + " 个高优先级、" + str(medium) + " 个中优先级数据体检项。"
        if issues else
        "本地数据体检未发现明显问题。"
    )
    return {
        "summary": {
            "headline": headline,
            "tone": tone,
            "files_present": present,
            "files_total": len(ALLOWED_FILES),
            "invalid_files": invalid,
            "issue_count": len(issues),
            "config_files": len(CONFIG_FILES),
            "personal_files": len(PERSONAL_DATA_FILES),
        },
        "files": file_rows,
        "issues": issues,
        "backup": backup_summary,
        "cache": cache_summary,
    }


def _inspect_json_file(path, filename):
    if not path.exists():
        return {"文件": filename, "状态": "缺失", "大小": "—", "更新时间": "—", "说明": "未生成"}
    size = path.stat().st_size
    updated = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    try:
        with path.open("r", encoding="utf-8-sig") as file:
            data = json.load(file)
        detail = _shape_detail(data)
        return {"文件": filename, "状态": "存在", "大小": _size_text(size), "更新时间": updated, "说明": detail}
    except Exception as exc:
        return {"文件": filename, "状态": "损坏", "大小": _size_text(size), "更新时间": updated, "说明": str(exc)[:80]}


def _portfolio_issues(portfolio):
    issues = []
    if not isinstance(portfolio, list):
        return [_issue("高", "portfolio.json", "持仓文件不是列表结构。")]
    seen = {}
    for item in portfolio:
        item = _as_dict(item)
        if not item:
            issues.append(_issue("高", "portfolio.json", "持仓列表存在非对象记录。"))
            continue
        code = str(item.get("code", "")).strip()
        if not code:
            issues.append(_issue("高", "portfolio.json", "存在缺少基金代码的持仓。"))
            continue
        seen[code] = seen.get(code, 0) + 1
        amount = _holding_amount(item)
        if amount < 0:
            issues.append(_issue("高", code, "持仓市值为负数，请检查导入数据。"))
        if _to_float(item.get("shares", 0)) == 0 and amount > 0:
            issues.append(_issue("中", code, "持仓金额大于 0 但份额为 0，可能需要重新校准。"))
    duplicates = [code for code, count in seen.items() if count > 1]
    for code in duplicates:
        issues.append(_issue("高", code, "存在重复持仓代码，请合并或重新导入。"))
    return issues


def _pending_issues(pending):
    issues = []
    if not isinstance(pending, list):
        return [_issue("高", "pending_orders.json", "待确认申购文件不是列表结构。")]
    today = datetime.now().date()
    for order in pending:
        order = _as_dict(order)
        if not order:
            issues.append(_issue("高", "pending_orders.json", "待确认申购列表存在非对象记录。"))
            continue
        if str(order.get("status") or "pending").strip() != "pending":
            continue
        expected = _parse_date(order.get("expected_confirm_date"))
        if expected and (today - expected).days > 3:
            issues.append(_issue("中", order.get("code", ""), "待确认申购超过预计确认日 3 天以上，请确认是否已转持仓。"))
    return issues


def _has_backup_relevant_data(base):
    for filename in BACKUP_RELEVANT_FILES:
        value = _load_json(base / filename, None)
        if isinstance(value, (list, dict)) and bool(value):
            return True
    return False


def _backup_summary(path):
    backups = sorted(path.glob("*.zip"), key=lambda item: item.stat().st_mtime, reverse=True) if path.exists() else []
    latest = backups[0] if backups else None
    return {
        "count": len(backups),
        "latest_backup": latest.name if latest else "",
        "latest_time": datetime.fromtimestamp(latest.stat().st_mtime).strftime("%Y-%m-%d %H:%M") if latest else "",
        "total_size": _size_text(sum(item.stat().st_size for item in backups)),
    }


def _cache_summary(base):
    cache_names = ["news_attribution_cache.json", "fund_flow_cache.json"]
    rows = []
    for name in cache_names:
        path = base / name
        if path.exists():
            rows.append({
                "缓存": name,
                "大小": _size_text(path.stat().st_size),
                "更新时间": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
            })
    earnings = list(base.glob("earnings_*.json"))
    if earnings:
        rows.append({
            "缓存": "earnings_*.json",
            "大小": _size_text(sum(path.stat().st_size for path in earnings)),
            "更新时间": datetime.fromtimestamp(max(path.stat().st_mtime for path in earnings)).strftime("%Y-%m-%d %H:%M"),
        })
    return rows


def _issue(level, target, message):
    return {"级别": level, "对象": str(target or "—"), "说明": message}


def _shape_detail(data):
    if isinstance(data, list):
        return str(len(data)) + " 条记录"
    if isinstance(data, dict):
        return str(len(data)) + " 个字段"
    return type(data).__name__


def _holding_amount(item):
    item = _as_dict(item)
    if item is None:
        return 0.0
    if "amount" in item:
        return _to_float(item.get("amount"))
    return _to_float(item.get("cost")) + _to_float(item.get("profit"))


def _load_json(path, default):
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8-sig") as file:
            return json.load(file)
    except Exception:
        return default


def _parse_date(value):
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _size_text(size):
    size = int(size or 0)
    if size < 1024:
        return str(size) + " B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _as_dict(value):
    return value if isinstance(value, dict) else {}
