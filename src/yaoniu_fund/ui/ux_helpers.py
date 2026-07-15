"""
UI experience helpers: pure logic for cold start, one-thing cards,
quick holdings paste, snapshot diffs, and simple decision win-rate.

No trading. No remote AI calls.
"""

from __future__ import annotations

import re
from datetime import date, datetime


def parse_quick_holdings_text(text):
    """Parse pasted lines into holding rows.

    Accepts:
      018229,10000,-500
      000001 5000 200
      018229｜易方达｜10000｜-300
    Columns: code, amount, profit[, name optional in middle].
    """
    rows = []
    errors = []
    for line_no, raw in enumerate(str(text or "").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = line.replace("｜", "|").replace("，", ",").replace("\t", " ")
        parts = [p.strip() for p in re.split(r"[,|;\s]+", line) if p.strip()]
        if len(parts) < 2:
            errors.append(f"第{line_no}行字段不足：需要 代码 市值 [收益]")
            continue
        code = re.sub(r"\D", "", parts[0])
        if len(code) < 6:
            # keep as-is if already looks like fund code
            code = str(parts[0]).strip()
        if not re.fullmatch(r"\d{6}", code):
            errors.append(f"第{line_no}行基金代码无效：{parts[0]}")
            continue
        # amount / profit: last two numbers if name present
        numbers = []
        name_bits = []
        for p in parts[1:]:
            try:
                numbers.append(float(p.replace(",", "").replace("%", "")))
            except ValueError:
                name_bits.append(p)
        if not numbers:
            errors.append(f"第{line_no}行缺少市值数字")
            continue
        amount = numbers[0]
        profit = numbers[1] if len(numbers) >= 2 else 0.0
        name = " ".join(name_bits).strip()
        rows.append({
            "code": code,
            "name": name,
            "amount": round(amount, 2),
            "profit": round(profit, 2),
        })
    if not rows and not errors:
        errors.append("没有识别到有效持仓行")
    return rows, errors


def format_one_thing_line(action):
    """One-line primary action for the console hero card."""
    action = action or {}
    kind = str(action.get("kind_label") or action.get("kind") or "动作")
    name = str(action.get("name") or action.get("code") or "持仓")
    code = str(action.get("code") or "").strip()
    headline = str(action.get("headline") or "").strip()
    amount = action.get("amount")
    parts = [f"今天就这一件：{kind} {name}"]
    if code:
        parts[0] += f"（{code}）"
    if headline:
        parts.append(headline)
    try:
        if amount is not None and float(amount) > 0:
            parts.append(f"约 {float(amount):,.0f} 元")
    except (TypeError, ValueError):
        pass
    return " · ".join(parts)


def build_snapshot_diff(current_holdings, previous_snapshot):
    """Compare current holdings vs previous daily snapshot (facts only)."""
    current = {}
    for h in current_holdings or []:
        code = str(h.get("code") or "").strip()
        if not code:
            continue
        current[code] = {
            "code": code,
            "name": h.get("name") or code,
            "amount": _money(h.get("amount")),
            "profit_pct": _money(h.get("profit_pct")),
        }
    previous = {}
    for h in (previous_snapshot or {}).get("holdings") or []:
        code = str(h.get("code") or "").strip()
        if not code:
            continue
        previous[code] = {
            "code": code,
            "name": h.get("name") or code,
            "amount": _money(h.get("value", h.get("amount"))),
            "profit_pct": _money(h.get("profit_pct")),
        }

    added = []
    removed = []
    changed = []
    for code, cur in current.items():
        if code not in previous:
            added.append(cur)
            continue
        prev = previous[code]
        delta = round(cur["amount"] - prev["amount"], 2)
        if abs(delta) >= 1:
            changed.append({
                **cur,
                "prev_amount": prev["amount"],
                "delta": delta,
            })
    for code, prev in previous.items():
        if code not in current:
            removed.append(prev)

    return {
        "previous_date": str((previous_snapshot or {}).get("date") or ""),
        "added": added,
        "removed": removed,
        "changed": changed,
        "has_diff": bool(added or removed or changed),
        "headline": _diff_headline(added, removed, changed, (previous_snapshot or {}).get("date")),
    }


def _diff_headline(added, removed, changed, prev_date):
    if not (added or removed or changed):
        return "与上次快照一致（或尚无历史快照）。"
    bits = []
    if prev_date:
        bits.append(f"相对 {prev_date}")
    if added:
        bits.append(f"新增 {len(added)} 只")
    if removed:
        bits.append(f"减少 {len(removed)} 只")
    if changed:
        bits.append(f"市值变动 {len(changed)} 只")
    return "、".join(bits) + "。请核对是否漏记申购/赎回。"


def summarize_win_rate(decision_review_summary):
    """Simple user-facing win-rate line from decision_review summary."""
    s = decision_review_summary or {}
    evaluated = int(s.get("evaluated_records") or 0)
    positive = int(s.get("positive_outcomes") or 0)
    negative = int(s.get("negative_outcomes") or 0)
    due = int(s.get("due_reviews") or 0)
    if evaluated <= 0:
        return {
            "ready": False,
            "rate_pct": None,
            "headline": "胜率待积累：先在决策单里保存「已执行/已跳过」等处理，几天后再看。",
            "due_reviews": due,
        }
    rate = round(positive / evaluated * 100, 1)
    return {
        "ready": True,
        "rate_pct": rate,
        "positive": positive,
        "negative": negative,
        "evaluated": evaluated,
        "due_reviews": due,
        "headline": (
            f"简易胜率 {rate}%（{positive}/{evaluated} 条可校验为正向；"
            f"承压 {negative} 条）。到期复盘 {due} 条。"
        ),
    }


def list_due_review_records(records, today=None, min_age_days=7):
    """Records marked review_later that are due."""
    today_date = _parse_date(today) or date.today()
    due = []
    for record in records or []:
        if str(record.get("user_action") or "") != "review_later":
            continue
        created = _parse_date(record.get("created_at"))
        if not created:
            continue
        age = (today_date - created).days
        if age >= min_age_days:
            item = dict(record)
            item["age_days"] = age
            due.append(item)
    due.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return due


def format_ai_meta(provider=None, model=None, generated_at=None, from_cache=False):
    bits = []
    if provider:
        bits.append(str(provider))
    if model:
        bits.append(str(model))
    if generated_at:
        bits.append("生成于 " + _short_time(generated_at))
    if from_cache:
        bits.append("今日缓存")
    return " · ".join(bits) if bits else "远程 AI"


def three_line_conclusion(advice):
    """Research / holding AI answer condensed to 3 lines."""
    advice = advice or {}
    label = str(advice.get("decision_label") or "观察").strip() or "观察"
    summary = str(advice.get("summary") or "").strip()
    plan = ""
    plans = advice.get("action_plan") or []
    if plans:
        plan = str(plans[0])
    elif advice.get("amount_text"):
        plan = str(advice.get("amount_text"))
    risk = ""
    warnings = advice.get("risk_warnings") or []
    if warnings:
        risk = str(warnings[0])
    return {
        "buy_or_not": label,
        "rhythm": plan or (summary[:80] if summary else "暂无明确节奏"),
        "risk": risk or "暂无额外风险条目",
        "summary": summary,
    }


def _money(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _parse_date(value):
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value)[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _short_time(value):
    text = str(value or "")
    if "T" in text:
        return text.replace("T", " ")[:16]
    return text[:16]


def parse_watch_codes_text(text):
    """Parse pasted fund codes for personal watchlist (codes only, no scoring)."""
    codes = []
    errors = []
    seen = set()
    for line_no, raw in enumerate(str(text or "").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # allow "018229 名字" or bare code
        token = re.split(r"[,|;\s]+", line)[0]
        code = re.sub(r"\D", "", token)
        if not re.fullmatch(r"\d{6}", code):
            errors.append(f"第{line_no}行代码无效：{token}")
            continue
        if code in seen:
            continue
        seen.add(code)
        name_bits = re.split(r"[,|;\s]+", line)[1:]
        name = " ".join(b for b in name_bits if b and not re.fullmatch(r"[\d.%-]+", b)).strip()
        codes.append({"code": code, "name": name})
    if not codes and not errors:
        errors.append("没有识别到有效基金代码")
    return codes, errors


def classify_ai_pause_reason(reason):
    """Map raw AI failure text into a short personal diagnosis + tip."""
    text = str(reason or "").strip()
    low = text.lower()
    if not text:
        return {
            "category": "unknown",
            "label": "未知原因",
            "tip": "到「设置 → AI 设置」确认远程开关与 Key，再点「重新生成今日决策」。",
            "raw": text,
        }
    if any(k in low for k in ("api key", "apikey", "unauthorized", "401", "invalid_api_key", "未配置", "key")):
        return {
            "category": "auth",
            "label": "密钥 / 鉴权问题",
            "tip": "检查 API Key 是否填对、是否过期；保存后点重新生成。",
            "raw": text,
        }
    if any(k in low for k in ("429", "rate limit", "too many", "限流", "quota")):
        return {
            "category": "rate_limit",
            "label": "限流 / 配额",
            "tip": "稍等 1～2 分钟再重试；或换模型/供应商。",
            "raw": text,
        }
    if any(k in low for k in ("timeout", "timed out", "超时", "connection", "connect", "network", "ssl")):
        return {
            "category": "network",
            "label": "网络 / 超时",
            "tip": "检查本机网络或代理（如 CLIProxy）后重试。",
            "raw": text,
        }
    if any(k in low for k in ("json", "parse", "empty", "返回为空", "未返回")):
        return {
            "category": "parse",
            "label": "模型输出异常",
            "tip": "点重新生成；若反复失败可换模型或降低输出长度。",
            "raw": text,
        }
    if any(k in text for k in ("未启用", "remote", "本地")):
        return {
            "category": "disabled",
            "label": "远程 AI 未启用",
            "tip": "打开「设置 → AI 设置」启用远程模型并保存。",
            "raw": text,
        }
    return {
        "category": "other",
        "label": "调用失败",
        "tip": "查看下方原始原因；确认 Key/模型后点「重新生成今日决策」。",
        "raw": text,
    }


def nav_freshness_level(nav_freshness_text):
    """Return severity for UI: ok | warn | bad | unknown."""
    text = str(nav_freshness_text or "")
    if not text or "暂无" in text:
        return "unknown"
    if "偏旧" in text or "建议刷新" in text:
        return "bad"
    if "略旧" in text:
        return "warn"
    if "较新" in text:
        return "ok"
    # parse "最旧 N 天"
    m = re.search(r"(\d+)\s*天", text)
    if m:
        days = int(m.group(1))
        if days <= 3:
            return "ok"
        if days <= 10:
            return "warn"
        return "bad"
    return "unknown"


def format_writeback_ledger(before, applied, kind="", amount=None):
    """One-screen ledger after local writeback (personal bookkeeping)."""
    before = before or {}
    applied = applied or {}
    if not applied.get("ok"):
        return {
            "ok": False,
            "headline": "写回失败",
            "lines": [str(applied.get("error") or "未知错误")],
        }
    mode = str(applied.get("mode") or "")
    mode_cn = {
        "created": "新建持仓",
        "increased": "增加仓位",
        "reduced": "降低仓位",
        "removed": "清仓",
    }.get(mode, mode)
    lines = [
        f"动作：{kind or '—'} → {mode_cn}",
        f"金额：{float(amount or applied.get('amount') or 0):,.2f} 元",
    ]
    if before:
        lines.append(
            f"写回前：份额 {float(before.get('shares') or 0):,.4f} · 成本 "
            f"{float(before.get('cost') or 0):,.2f} 元"
        )
    if mode == "removed":
        lines.append("写回后：已从本地账本移除该基金")
    else:
        lines.append(
            f"写回后：份额 {float(applied.get('shares') or 0):,.4f}"
            + (
                f" · 成本 {float(applied.get('cost') or before.get('cost') or 0):,.2f} 元"
                if applied.get("cost") is not None or before.get("cost") is not None
                else ""
            )
        )
    lines.append("说明：仅更新本机 portfolio.json，不对接支付宝/券商。")
    return {
        "ok": True,
        "headline": f"账本已更新：{mode_cn}",
        "lines": lines,
        "mode": mode,
    }


def backup_reminder_status(latest_backup_mtime=None, today=None, warn_after_days=7):
    """Personal backup nudge — no multi-tenant, just age of last backup file."""
    today_date = _parse_date(today) or date.today()
    if latest_backup_mtime is None:
        return {
            "needed": True,
            "days": None,
            "headline": "尚未发现本地备份。建议到「设置 → 备份与恢复」导出一份完整备份。",
        }
    if isinstance(latest_backup_mtime, datetime):
        latest = latest_backup_mtime.date()
    elif isinstance(latest_backup_mtime, date):
        latest = latest_backup_mtime
    else:
        latest = _parse_date(latest_backup_mtime)
    if not latest:
        return {
            "needed": True,
            "days": None,
            "headline": "备份日期无法识别。建议重新导出完整备份。",
        }
    days = (today_date - latest).days
    if days >= warn_after_days:
        return {
            "needed": True,
            "days": days,
            "headline": f"距离上次备份约 {days} 天。个人数据建议每周导出一次完整备份。",
        }
    return {
        "needed": False,
        "days": days,
        "headline": f"最近备份约 {days} 天前，暂可继续使用。",
    }


def enrich_due_review_row(record, current_holding=None):
    """Personal 7-day review line: then AI / you / now PnL."""
    record = record or {}
    holding = current_holding or {}
    now_pct = holding.get("profit_pct")
    try:
        now_text = f"{float(now_pct):+.1f}%" if now_pct is not None and str(now_pct) != "" else "—"
    except (TypeError, ValueError):
        now_text = "—"
    then_pct = record.get("snapshot_profit_pct")
    if then_pct is None and isinstance(record.get("snapshot"), dict):
        then_pct = record.get("snapshot", {}).get("profit_pct")
    try:
        then_text = f"{float(then_pct):+.1f}%" if then_pct is not None and str(then_pct) != "" else "—"
    except (TypeError, ValueError):
        then_text = "—"
    return {
        "基金": f"{record.get('fund_name') or ''}（{record.get('fund_code') or ''}）",
        "当时AI": record.get("advisor_kind_label") or record.get("advisor_kind") or "—",
        "你的处理": record.get("user_action_label") or record.get("user_action") or "—",
        "当时收益": then_text,
        "现在收益": now_text,
        "已过天数": record.get("age_days"),
        "备注": (record.get("user_note") or "")[:40],
    }
