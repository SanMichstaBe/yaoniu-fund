"""
Local history storage for user handling of daily investment decisions.
"""

from datetime import datetime
from functools import wraps

from yaoniu_fund.infrastructure.storage.json_store import (
    DataFileError,
    load_json_file,
    process_file_lock,
    save_json_file,
)


def _history_write_locked(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with process_file_lock(self.path):
            return method(self, *args, **kwargs)

    return wrapped


ACTION_LABELS = {
    "executed": "已执行",
    "skipped": "已跳过",
    "watch": "继续观察",
    "planned": "已加入计划",
    "review_later": "7天后复盘",
    "disagreed": "不同意",
    "ignored": "已忽略",
}


class DecisionActionHistoryManager:
    def __init__(self, path="decision_action_history.json"):
        self.path = path

    def list_records(self, fund_code=None, user_action=None, start_date=None, end_date=None):
        records = self._load()
        if fund_code:
            target = str(fund_code).strip()
            records = [record for record in records if str(record.get("fund_code", "")).strip() == target]
        if user_action:
            target_action = str(user_action).strip()
            records = [record for record in records if str(record.get("user_action", "")).strip() == target_action]
        if start_date:
            records = [record for record in records if _record_date(record) >= str(start_date)]
        if end_date:
            records = [record for record in records if _record_date(record) <= str(end_date)]
        return sorted(records, key=lambda record: str(record.get("created_at", "")), reverse=True)

    @_history_write_locked
    def add_record(
        self,
        action,
        user_action,
        executed_amount=0.0,
        user_note="",
        portfolio_total=0.0,
        now=None,
        transaction_id="",
        payload_fingerprint="",
        actual_nav=None,
        actual_shares=None,
        writeback=False,
        allow_same_day=False,
    ):
        action = action or {}
        fund_code = str(action.get("code", "")).strip()
        advisor_kind = str(action.get("kind", "")).strip()
        if not fund_code or not advisor_kind:
            return None

        created_at = str(now or datetime.now().astimezone().isoformat(timespec="seconds"))
        action_key = str(user_action or "").strip()
        fingerprint = str(payload_fingerprint or "").strip()
        txn = str(transaction_id or "").strip()
        records = self._load()
        created_date = created_at[:10]

        if txn:
            for existing in records:
                if str(existing.get("transaction_id") or "").strip() == txn:
                    existing_fingerprint = str(existing.get("payload_fingerprint") or "").strip()
                    if fingerprint and existing_fingerprint and existing_fingerprint != fingerprint:
                        raise ValueError("相同交易编号已存在但成交参数不一致")
                    return existing

        if not allow_same_day:
            for existing in records:
                if (
                    str(existing.get("fund_code", "")).strip() == fund_code
                    and str(existing.get("advisor_kind", "")).strip() == advisor_kind
                    and str(existing.get("user_action", "")).strip() == action_key
                    and _record_date(existing) == created_date
                    and not existing.get("writeback")
                ):
                    return None

        record = {
            "id": _build_id(created_at, len(records) + 1),
            "created_at": created_at,
            "fund_code": fund_code,
            "fund_name": str(action.get("name") or ("基金" + fund_code)),
            "advisor_kind": advisor_kind,
            "advisor_kind_label": str(action.get("kind_label") or advisor_kind),
            "headline": str(action.get("headline") or ""),
            "reason": str(action.get("reason") or ""),
            "risk_note": str(action.get("risk_note") or ""),
            "advisor_amount": _to_float(action.get("amount")),
            "user_action": action_key,
            "user_action_label": ACTION_LABELS.get(action_key, action_key),
            "executed_amount": _to_float(executed_amount),
            "user_note": str(user_note or "").strip(),
            "confidence": _normalize_confidence(action.get("confidence")),
            "transaction_id": txn,
            "payload_fingerprint": fingerprint,
            "actual_nav": None if actual_nav is None else _to_float(actual_nav),
            "actual_shares": None if actual_shares is None else _to_float(actual_shares),
            "writeback": bool(writeback),
            "snapshot": {
                "profit_pct": _to_float(action.get("profit_pct")),
                "holding_value": _to_float(action.get("value")),
                "total_value": _to_float(portfolio_total),
            },
        }
        records.append(record)
        save_json_file(self.path, records)
        return record

    def _load(self):
        data = load_json_file(self.path, [], strict=True)
        if isinstance(data, list):
            return data
        raise DataFileError(self.path, "决策执行历史结构无效")


def _normalize_confidence(confidence):
    if not isinstance(confidence, dict):
        return {"level": "low", "label": "低可信", "reasons": ["未提供可信度信息"]}
    reasons = confidence.get("reasons")
    if not isinstance(reasons, list) or not reasons:
        reasons = ["未提供可信度信息"]
    return {
        "level": str(confidence.get("level") or "low"),
        "label": str(confidence.get("label") or "低可信"),
        "reasons": [str(reason) for reason in reasons],
    }


def _build_id(created_at, sequence):
    compact = "".join(ch for ch in str(created_at) if ch.isdigit())
    return compact + "-" + str(sequence).zfill(4)


def _record_date(record):
    return str(record.get("created_at", ""))[:10]


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)
