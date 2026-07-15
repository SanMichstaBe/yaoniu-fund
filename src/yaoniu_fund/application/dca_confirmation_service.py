"""Reliable application workflow for AI-independent scheduled-investment confirmation."""

from __future__ import annotations

import calendar
import copy
import math
import re
import uuid
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, DecimalException, InvalidOperation, localcontext

DCA_SCHEMA_VERSION = 2
EVENT_PENDING = "pending"
EVENT_CONFIRMED = "confirmed"
EVENT_SKIPPED = "skipped"
TERMINAL_EVENT_STATUSES = {EVENT_CONFIRMED, EVENT_SKIPPED}
CONFIRMATION_SOURCE = "dca_confirmation_center"
_LEGACY_PLAN_NAMESPACE = uuid.UUID("0c72e677-778a-52ae-83dc-d8b743388001")
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONEY_QUANTUM = Decimal("0.01")
_UNIT_QUANTUM = Decimal("0.0001")
_VALID_EVENT_STATUSES = {EVENT_PENDING, EVENT_CONFIRMED, EVENT_SKIPPED}


class DCAServiceError(Exception):
    def __init__(self, error_code, message):
        super().__init__(message)
        self.error_code = error_code
        self.message = message


def prepare_dca_confirmation_center(manager, *, today=None, now=None):
    """Migrate plans and materialize due events without reading market data."""
    try:
        today_date = _strict_date(
            date.today() if today is None else today,
            "invalid_today",
            "准备日期无效",
        )
        now_text = _normalize_now(now)
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)

    try:
        with manager.transaction_lock:
            before = copy.deepcopy(manager.portfolio)
            created_events = 0
            migrated_plans = 0
            changed = False
            try:
                _validate_portfolio_container(manager.portfolio)
                for holding in manager.portfolio:
                    result = _prepare_holding_inplace(holding, today_date, now_text)
                    created_events += result["created_events"]
                    migrated_plans += int(result["migrated"])
                    changed = changed or result["changed"]
                _validate_portfolio_event_uniqueness(manager.portfolio)
            except DCAServiceError as exc:
                _restore_memory(manager, before)
                return _error(exc.error_code, exc.message)
            except Exception:
                _restore_memory(manager, before)
                return _internal_error("定投确认中心准备失败，未修改账本")

            if changed:
                persisted = _persist_or_restore(manager, before)
                if not persisted["ok"]:
                    return persisted

            pending = len(
                _list_events_from_portfolio(manager.portfolio, status=EVENT_PENDING)
            )
            return {
                "ok": True,
                "changed": changed,
                "created_events": created_events,
                "migrated_plans": migrated_plans,
                "pending_count": pending,
            }
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)
    except Exception:
        return _internal_error("定投确认中心暂时不可用")


def preview_dca_events(manager, *, today=None, status=EVENT_PENDING, plan_id=None, code=None):
    """Read-only preview including events not materialized to disk yet."""
    try:
        today_date = _strict_date(
            date.today() if today is None else today,
            "invalid_today",
            "预览日期无效",
        )
        normalized_status = _normalize_status_filter(status)
        now_text = datetime.now().astimezone().isoformat(timespec="seconds")
        with _manager_read_lock(manager):
            portfolio_snapshot = copy.deepcopy(manager.portfolio)
        _validate_portfolio_container(portfolio_snapshot)
        for holding in portfolio_snapshot:
            _prepare_holding_inplace(holding, today_date, now_text)
        _validate_portfolio_event_uniqueness(portfolio_snapshot)
        return _list_events_from_portfolio(
            portfolio_snapshot,
            status=normalized_status,
            plan_id=plan_id,
            code=code,
        )
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)
    except Exception:
        return _internal_error("定投事项预览失败")


def list_dca_events(manager, *, status=None, plan_id=None, code=None):
    """List persisted DCA events without creating or modifying anything."""
    try:
        normalized_status = _normalize_status_filter(status)
        with _manager_read_lock(manager):
            snapshot = copy.deepcopy(manager.portfolio)
        _validate_portfolio_container(snapshot)
        _validate_portfolio_event_uniqueness(snapshot)
        return _list_events_from_portfolio(
            snapshot,
            status=normalized_status,
            plan_id=plan_id,
            code=code,
        )
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)
    except Exception:
        return _internal_error("定投事项读取失败")


def aggregate_due_events(events):
    """Aggregate individual pending events into the legacy preview schema."""
    if isinstance(events, dict) and events.get("ok") is False:
        return copy.deepcopy(events)
    if events is None:
        events = []
    if not isinstance(events, (list, tuple)):
        return _error("invalid_event_list", "定投事项列表无效")

    groups = {}
    try:
        for event in events:
            if not isinstance(event, dict):
                raise DCAServiceError("invalid_event_list", "定投事项列表无效")
            plan_key = str(event.get("plan_id") or "").strip()
            code_key = str(event.get("code") or "").strip()
            if not plan_key or not code_key:
                raise DCAServiceError("invalid_event_list", "定投事项缺少计划或基金标识")
            amount = _positive_quantized_float(
                event.get("planned_amount"),
                _MONEY_QUANTUM,
                "invalid_event_list",
                "定投事项计划金额无效",
            )
            scheduled = _strict_date(
                event.get("scheduled_date"),
                "invalid_event_list",
                "定投事项计划日期无效",
            ).isoformat()
            event_id = str(event.get("event_id") or "").strip()
            if event_id != _event_id(plan_key, scheduled):
                raise DCAServiceError("invalid_event_list", "定投事项标识无效")
            frequency = str(event.get("frequency") or "daily").strip().lower()
            start_date = str(event.get("start_date") or "").strip()
            key = (plan_key, code_key, amount, frequency, start_date)
            group = groups.setdefault(key, {
                "plan_id": plan_key,
                "code": code_key,
                "name": str(event.get("name") or ""),
                "amount": amount,
                "frequency": frequency,
                "start_date": start_date,
                "last_record_date": str(event.get("last_record_date") or ""),
                "due_dates": [],
                "event_ids": [],
            })
            group["due_dates"].append(scheduled)
            group["event_ids"].append(event_id)
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)
    except Exception:
        return _internal_error("定投事项汇总失败")

    rows = []
    for group in groups.values():
        paired = sorted(zip(group["due_dates"], group["event_ids"]))
        group["due_dates"] = [item[0] for item in paired]
        group["event_ids"] = [item[1] for item in paired]
        group["due_count"] = len(paired)
        rows.append(group)
    rows.sort(key=lambda item: ((item.get("due_dates") or [""])[0], item.get("code") or ""))
    return rows


def save_dca_plan(
        manager, code, name, amount, start_date, enabled=True, frequency="daily",
        day_of_week=1, day_of_month=1, *, today=None, now=None):
    """Create or update a plan after freezing all old-schedule events through today."""
    try:
        today_date = _strict_date(
            date.today() if today is None else today,
            "invalid_today",
            "计划生效日期无效",
        )
        now_text = _normalize_now(now)
        normalized = _normalize_plan_inputs(
            code,
            name,
            amount,
            start_date,
            enabled,
            frequency,
            day_of_week,
            day_of_month,
        )
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)

    try:
        with manager.transaction_lock:
            before = copy.deepcopy(manager.portfolio)
            try:
                _validate_portfolio_container(manager.portfolio)
                holding = _find_holding_by_code(manager.portfolio, normalized["code"])
                created_holding = holding is None
                if holding is None:
                    holding = {
                        "code": normalized["code"],
                        "name": normalized["name"],
                        "cost": 0,
                        "shares": 0,
                        "entry_nav": 0,
                        "add_date": normalized["start_date"],
                        "dca_records": [],
                        "execution_records": [],
                        "dca_events": [],
                    }
                    manager.portfolio.append(holding)

                existing_plan = holding.get("dca_plan")
                if existing_plan is not None and not isinstance(existing_plan, dict):
                    raise DCAServiceError("invalid_plan", "定投计划数据无效，未保存")

                _validate_holding_ledger_stores(holding, create_missing=True)
                _validate_or_create_event_store(holding)
                if isinstance(existing_plan, dict):
                    _prepare_holding_inplace(holding, today_date, now_text)
                    existing_plan = holding.get("dca_plan") or {}
                    plan_id = str(existing_plan.get("plan_id") or "").strip()
                    created_at = str(existing_plan.get("created_at") or now_text)
                    materialized_through = str(
                        existing_plan.get("materialized_through")
                        or today_date.isoformat()
                    )
                    legacy_through = str(
                        existing_plan.get("legacy_handled_through") or ""
                    )
                    last_record_date = str(
                        existing_plan.get("last_record_date") or ""
                    )
                    created_plan = False
                else:
                    plan_id = _new_plan_id(manager.portfolio)
                    created_at = now_text
                    cursor = _day_before(_strict_date(
                        normalized["start_date"],
                        "invalid_start_date",
                        "定投开始日期无效",
                    ))
                    materialized_through = (
                        cursor.isoformat()
                        if normalized["enabled"]
                        else today_date.isoformat()
                    )
                    legacy_through = ""
                    last_record_date = ""
                    created_plan = True

                holding["name"] = holding.get("name") or normalized["name"]
                holding["dca_plan"] = {
                    "schema_version": DCA_SCHEMA_VERSION,
                    "plan_id": plan_id,
                    "amount": normalized["amount"],
                    "start_date": normalized["start_date"],
                    "enabled": normalized["enabled"],
                    "frequency": normalized["frequency"],
                    "day_of_week": normalized["day_of_week"],
                    "day_of_month": normalized["day_of_month"],
                    "materialized_through": materialized_through,
                    "legacy_handled_through": legacy_through,
                    "last_record_date": last_record_date,
                    "created_at": created_at,
                    "updated_at": now_text,
                }
                _validate_portfolio_event_uniqueness(manager.portfolio)
            except DCAServiceError as exc:
                _restore_memory(manager, before)
                return _error(exc.error_code, exc.message)
            except Exception:
                _restore_memory(manager, before)
                return _internal_error("定投计划保存失败，未修改账本")

            persisted = _persist_or_restore(manager, before)
            if not persisted["ok"]:
                return persisted
            return {
                "ok": True,
                "created_holding": created_holding,
                "created_plan": created_plan,
                "plan_id": plan_id,
            }
    except Exception:
        return _internal_error("定投计划保存服务暂时不可用")


def set_dca_plan_enabled(manager, code, enabled, *, today=None, now=None):
    """Pause/resume after materializing old pending events through today."""
    try:
        today_date = _strict_date(
            date.today() if today is None else today,
            "invalid_today",
            "操作日期无效",
        )
        now_text = _normalize_now(now)
        normalized_code = _required_text(code, "invalid_plan", "基金代码不能为空")
        next_enabled = _strict_bool(enabled, "invalid_enabled", "定投启停状态无效")
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)

    try:
        with manager.transaction_lock:
            before = copy.deepcopy(manager.portfolio)
            try:
                _validate_portfolio_container(manager.portfolio)
                holding = _find_holding_by_code(manager.portfolio, normalized_code)
                if not holding or not isinstance(holding.get("dca_plan"), dict):
                    return _error("plan_not_found", "未找到定投计划")
                prepared = _prepare_holding_inplace(holding, today_date, now_text)
                plan = holding["dca_plan"]
                current_enabled = _strict_bool(
                    plan.get("enabled"), "invalid_plan", "定投计划启停状态无效"
                )
                idempotent = current_enabled == next_enabled
                if not idempotent:
                    plan["enabled"] = next_enabled
                    plan["materialized_through"] = today_date.isoformat()
                    plan["updated_at"] = now_text
                _validate_portfolio_event_uniqueness(manager.portfolio)
                changed = bool(prepared["changed"] or not idempotent)
            except DCAServiceError as exc:
                _restore_memory(manager, before)
                return _error(exc.error_code, exc.message)
            except Exception:
                _restore_memory(manager, before)
                return _internal_error("定投计划启停失败，未修改账本")

            if changed:
                persisted = _persist_or_restore(manager, before)
                if not persisted["ok"]:
                    return persisted
            return {
                "ok": True,
                "idempotent": idempotent,
                "enabled": next_enabled,
                "changed": changed,
            }
    except Exception:
        return _internal_error("定投计划启停服务暂时不可用")


def delete_dca_plan(manager, code, *, today=None, now=None):
    """Delete only the future schedule; already materialized events remain visible."""
    try:
        today_date = _strict_date(
            date.today() if today is None else today,
            "invalid_today",
            "操作日期无效",
        )
        now_text = _normalize_now(now)
        normalized_code = _required_text(code, "invalid_plan", "基金代码不能为空")
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)

    try:
        with manager.transaction_lock:
            before = copy.deepcopy(manager.portfolio)
            try:
                _validate_portfolio_container(manager.portfolio)
                holding = _find_holding_by_code(manager.portfolio, normalized_code)
                if not holding or not isinstance(holding.get("dca_plan"), dict):
                    return _error("plan_not_found", "未找到定投计划")
                _prepare_holding_inplace(holding, today_date, now_text)
                plan_id = str(holding["dca_plan"].get("plan_id") or "").strip()
                del holding["dca_plan"]
                _validate_portfolio_event_uniqueness(manager.portfolio)
                pending_count = sum(
                    1
                    for event in holding.get("dca_events", [])
                    if event.get("plan_id") == plan_id
                    and event.get("status") == EVENT_PENDING
                )
            except DCAServiceError as exc:
                _restore_memory(manager, before)
                return _error(exc.error_code, exc.message)
            except Exception:
                _restore_memory(manager, before)
                return _internal_error("定投计划删除失败，未修改账本")

            persisted = _persist_or_restore(manager, before)
            if not persisted["ok"]:
                return persisted
            return {
                "ok": True,
                "plan_id": plan_id,
                "pending_count": pending_count,
            }
    except Exception:
        return _internal_error("定投计划删除服务暂时不可用")


def preview_dca_confirmation(
        manager, event_id, *, actual_date, actual_amount,
        actual_nav=None, actual_shares=None, today=None):
    """Validate an intended confirmation and return a side-effect-free ledger preview."""
    try:
        today_date = _strict_date(
            date.today() if today is None else today,
            "invalid_today",
            "预览日期无效",
        )
        normalized_event_id = _required_text(
            event_id, "invalid_event_id", "定投事项标识不能为空"
        )
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)

    try:
        with _manager_read_lock(manager):
            _validate_portfolio_container(manager.portfolio)
            _validate_portfolio_event_uniqueness(manager.portfolio)
            found = _find_unique_event(manager.portfolio, normalized_event_id)
            if not found:
                return _error("event_not_found", "待确认定投事项不存在或状态已变化")
            holding, event = found
            _validate_event_shape(event, expected_code=holding.get("code"))
            if event.get("status") != EVENT_PENDING:
                return _error("event_state_conflict", "该定投事项已处理", conflict=True)
            normalized = _normalize_confirmation(
                event, actual_date, actual_amount, actual_nav, actual_shares, today_date,
            )
            ledger = _ledger_preview(holding, normalized)
            return {
                "ok": True,
                "event_id": normalized_event_id,
                "actual_date": normalized["actual_date"],
                "actual_amount": normalized["actual_amount"],
                "actual_nav": normalized["actual_nav"],
                "actual_shares": normalized["actual_shares"],
                "confirmation_mode": normalized["confirmation_mode"],
                **ledger,
            }
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)
    except Exception:
        return _internal_error("定投成交预览失败")


def confirm_dca_event(
        manager, event_id, *, actual_date, actual_amount,
        actual_nav=None, actual_shares=None, note="", today=None, now=None):
    """Confirm one materialized event and atomically update all local ledgers."""
    try:
        today_date = _strict_date(
            date.today() if today is None else today,
            "invalid_today",
            "确认日期无效",
        )
        now_text = _normalize_now(now)
        normalized_event_id = _required_text(
            event_id, "invalid_event_id", "定投事项标识不能为空"
        )
        normalized_note = str(note or "").strip()
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)
    except Exception:
        return _error("invalid_note", "成交备注无效")

    try:
        with manager.transaction_lock:
            before = copy.deepcopy(manager.portfolio)
            try:
                _validate_portfolio_container(manager.portfolio)
                _validate_portfolio_event_uniqueness(manager.portfolio)
                found = _find_unique_event(manager.portfolio, normalized_event_id)
                if not found:
                    return _error("event_not_found", "待确认定投事项不存在或状态已变化")
                holding, event = found
                _validate_event_shape(event, expected_code=holding.get("code"))
                normalized = _normalize_confirmation(
                    event,
                    actual_date,
                    actual_amount,
                    actual_nav,
                    actual_shares,
                    today_date,
                )

                status = str(event.get("status") or "")
                if status == EVENT_CONFIRMED:
                    _validate_confirmed_event_integrity(holding, event)
                    if _stored_confirmation_matches(
                            event, normalized, normalized_note):
                        return _confirmed_result(event, idempotent=True)
                    return _error(
                        "event_payload_conflict",
                        "该计划日已用不同成交数据确认",
                        conflict=True,
                    )
                if status != EVENT_PENDING:
                    return _error(
                        "event_state_conflict",
                        "该计划日已标记未执行，不能再确认成交",
                        conflict=True,
                    )

                _validate_holding_ledger_stores(holding, create_missing=True)
                _ensure_event_has_no_ledger_records(holding, normalized_event_id)
                ledger = _ledger_preview(holding, normalized)
                transaction_id = _new_transaction_id(manager.portfolio)

                event.update({
                    "status": EVENT_CONFIRMED,
                    "resolved_at": now_text,
                    "transaction_id": transaction_id,
                    "actual_date": normalized["actual_date"],
                    "actual_amount": normalized["actual_amount"],
                    "actual_nav": normalized["actual_nav"],
                    "actual_shares": normalized["actual_shares"],
                    "confirmation_mode": normalized["confirmation_mode"],
                    "note": normalized_note,
                    "skip_reason": "",
                    "source": CONFIRMATION_SOURCE,
                })
                holding["cost"] = ledger["after_cost"]
                holding["shares"] = ledger["after_shares"]
                reopened = str(holding.get("status") or "open") == "closed"
                if reopened:
                    holding["status"] = "open"
                    holding["entry_nav"] = normalized["actual_nav"]
                    holding["add_date"] = normalized["actual_date"]
                    holding.pop("closed_at", None)
                    holding.pop("close_reason", None)
                elif _entry_nav_is_empty(holding.get("entry_nav")):
                    holding["entry_nav"] = normalized["actual_nav"]

                common_record = {
                    "event_id": normalized_event_id,
                    "plan_id": str(event.get("plan_id") or ""),
                    "transaction_id": transaction_id,
                    "scheduled_date": str(event.get("scheduled_date") or ""),
                    "date": normalized["actual_date"],
                    "confirmed_at": now_text,
                    "amount": normalized["actual_amount"],
                    "nav": normalized["actual_nav"],
                    "shares": normalized["actual_shares"],
                    "confirmation_mode": normalized["confirmation_mode"],
                    "note": normalized_note,
                    "source": CONFIRMATION_SOURCE,
                }
                holding["dca_records"].append({
                    **common_record,
                    "type": "confirmed_dca",
                    "status": EVENT_CONFIRMED,
                })
                holding["execution_records"].append({
                    **common_record,
                    "kind": "dca",
                    "type": "dca_confirmation",
                    "status": EVENT_CONFIRMED,
                })
                _refresh_last_record_date(
                    holding, str(event.get("plan_id") or "")
                )
                _validate_confirmed_event_integrity(holding, event)
                _validate_portfolio_event_uniqueness(manager.portfolio)
            except DCAServiceError as exc:
                _restore_memory(manager, before)
                return _error(exc.error_code, exc.message)
            except Exception:
                _restore_memory(manager, before)
                return _internal_error("定投成交确认失败，未修改账本")

            persisted = _persist_or_restore(manager, before)
            if not persisted["ok"]:
                return persisted
            return {
                **_confirmed_result(event, idempotent=False),
                **ledger,
            }
    except Exception:
        return _internal_error("定投成交确认服务暂时不可用")


def skip_dca_event(manager, event_id, *, reason="", now=None):
    """Resolve one scheduled date as not executed without changing holdings."""
    try:
        now_text = _normalize_now(now)
        normalized_event_id = _required_text(
            event_id, "invalid_event_id", "定投事项标识不能为空"
        )
        normalized_reason = str(reason or "").strip()
    except DCAServiceError as exc:
        return _error(exc.error_code, exc.message)
    except Exception:
        return _error("invalid_reason", "未执行原因无效")

    try:
        with manager.transaction_lock:
            before = copy.deepcopy(manager.portfolio)
            try:
                _validate_portfolio_container(manager.portfolio)
                _validate_portfolio_event_uniqueness(manager.portfolio)
                found = _find_unique_event(manager.portfolio, normalized_event_id)
                if not found:
                    return _error("event_not_found", "待确认定投事项不存在或状态已变化")
                holding, event = found
                _validate_event_shape(event, expected_code=holding.get("code"))
                status = str(event.get("status") or "")
                if status == EVENT_SKIPPED:
                    if str(event.get("skip_reason") or "").strip() != normalized_reason:
                        return _error(
                            "event_payload_conflict",
                            "该计划日已用不同原因标记未执行",
                            conflict=True,
                        )
                    return {
                        "ok": True,
                        "idempotent": True,
                        "event_id": normalized_event_id,
                        "transaction_id": "",
                        "status": EVENT_SKIPPED,
                    }
                if status != EVENT_PENDING:
                    return _error(
                        "event_state_conflict",
                        "该计划日已确认成交，不能标记未执行",
                        conflict=True,
                    )

                event.update({
                    "status": EVENT_SKIPPED,
                    "resolved_at": now_text,
                    "skip_reason": normalized_reason,
                    "transaction_id": "",
                    "source": CONFIRMATION_SOURCE,
                })
                _refresh_last_record_date(
                    holding, str(event.get("plan_id") or "")
                )
            except DCAServiceError as exc:
                _restore_memory(manager, before)
                return _error(exc.error_code, exc.message)
            except Exception:
                _restore_memory(manager, before)
                return _internal_error("定投事项标记失败，未修改账本")

            persisted = _persist_or_restore(manager, before)
            if not persisted["ok"]:
                return persisted
            return {
                "ok": True,
                "idempotent": False,
                "event_id": normalized_event_id,
                "transaction_id": "",
                "status": EVENT_SKIPPED,
            }
    except Exception:
        return _internal_error("定投事项标记服务暂时不可用")


def _prepare_holding_inplace(holding, today_date, now_text):
    if not isinstance(holding, dict):
        raise DCAServiceError("invalid_portfolio", "持仓数据无效")

    plan = holding.get("dca_plan")
    if plan is None:
        return {"changed": False, "migrated": False, "created_events": 0}
    if not isinstance(plan, dict):
        raise DCAServiceError("invalid_plan", "定投计划数据无效")

    changed = False
    migrated = False
    events = holding.get("dca_events")
    if events is None:
        holding["dca_events"] = []
        events = holding["dca_events"]
        changed = True
        migrated = True
    if not isinstance(events, list) or not all(isinstance(item, dict) for item in events):
        raise DCAServiceError("invalid_event_store", "定投确认事项数据无效")
    records = holding.get("dca_records", [])
    if not isinstance(records, list) or not all(isinstance(item, dict) for item in records):
        raise DCAServiceError("invalid_record_store", "定投流水数据无效")

    code = _required_text(holding.get("code"), "invalid_plan", "定投计划缺少基金代码")
    name = str(holding.get("name") or code)
    start_date = _strict_date(plan.get("start_date"), "invalid_start_date", "定投开始日期无效")
    frequency = str(plan.get("frequency") or "daily").strip().lower()
    if frequency not in {"daily", "weekly", "monthly"}:
        raise DCAServiceError("invalid_frequency", "定投频率无效")
    amount_source = _plan_amount_source(plan)
    planned_amount = _positive_quantized_float(
        amount_source,
        _MONEY_QUANTUM,
        "invalid_plan",
        "定投计划金额无效",
    )
    enabled = _strict_bool(plan.get("enabled"), "invalid_plan", "定投计划启停状态无效")
    day_of_week = _strict_integer(
        plan.get("day_of_week", 1), "invalid_plan", "每周定投日期无效"
    )
    day_of_month = _strict_integer(
        plan.get("day_of_month", 1), "invalid_plan", "每月定投日期无效"
    )
    if frequency == "weekly" and not 0 <= day_of_week <= 6:
        raise DCAServiceError("invalid_plan", "每周定投日期无效")
    if frequency == "monthly" and not 1 <= day_of_month <= 31:
        raise DCAServiceError("invalid_plan", "每月定投日期无效")

    normalized_plan_fields = {
        "amount": planned_amount,
        "start_date": start_date.isoformat(),
        "enabled": enabled,
        "frequency": frequency,
        "day_of_week": day_of_week if frequency == "weekly" else 1,
        "day_of_month": day_of_month if frequency == "monthly" else 1,
    }
    for key, value in normalized_plan_fields.items():
        if plan.get(key) != value:
            plan[key] = value
            changed = True

    plan_id = str(plan.get("plan_id") or "").strip()
    if not plan_id:
        plan_id = _legacy_plan_id(code, plan)
        plan["plan_id"] = plan_id
        changed = True
        migrated = True
    if plan.get("schema_version") != DCA_SCHEMA_VERSION:
        plan["schema_version"] = DCA_SCHEMA_VERSION
        changed = True
        migrated = True
    if not plan.get("created_at"):
        plan["created_at"] = now_text
        changed = True

    if "legacy_handled_through" not in plan:
        legacy_through = _legacy_handled_through(plan, records)
        plan["legacy_handled_through"] = legacy_through
        changed = True
        migrated = True
    else:
        legacy_through = str(plan.get("legacy_handled_through") or "")
        if legacy_through:
            legacy_through = _strict_date(
                legacy_through,
                "invalid_legacy_cursor",
                "定投历史处理日期无效",
            ).isoformat()
            if plan.get("legacy_handled_through") != legacy_through:
                plan["legacy_handled_through"] = legacy_through
                changed = True

    last_record_text = str(plan.get("last_record_date") or "").strip()
    if last_record_text:
        normalized_last_record = _strict_date(
            last_record_text,
            "invalid_last_record_date",
            "定投最后处理日期无效",
        ).isoformat()
        if plan.get("last_record_date") != normalized_last_record:
            plan["last_record_date"] = normalized_last_record
            changed = True

    materialized = str(plan.get("materialized_through") or "").strip()
    if materialized:
        materialized_date = _strict_date(
            materialized, "invalid_materialized_date", "定投事件游标无效",
        )
    elif not enabled:
        materialized_date = today_date
        plan["materialized_through"] = materialized_date.isoformat()
        changed = True
        migrated = True
    else:
        baseline = (
            _strict_date(legacy_through, "invalid_legacy_cursor", "定投历史处理日期无效")
            if legacy_through
            else None
        )
        materialized_date = baseline or _day_before(start_date)
        plan["materialized_through"] = materialized_date.isoformat()
        changed = True
        migrated = True

    event_index = {}
    for event in events:
        _validate_event_shape(event, expected_code=code)
        event_id = str(event.get("event_id") or "").strip()
        if event_id in event_index:
            raise DCAServiceError("duplicate_event_id", "定投确认事项存在重复 ID")
        event_index[event_id] = event

    created_events = 0
    if enabled and materialized_date < today_date:
        schedule_start = max(start_date, materialized_date + timedelta(days=1))
        for scheduled in _iter_schedule_dates(
                schedule_start, today_date, frequency, day_of_week, day_of_month):
            scheduled_text = scheduled.isoformat()
            event_id = _event_id(plan_id, scheduled_text)
            if event_id in event_index:
                continue
            event = {
                "event_id": event_id,
                "plan_id": plan_id,
                "code": code,
                "name": name,
                "scheduled_date": scheduled_text,
                "planned_amount": planned_amount,
                "frequency": frequency,
                "start_date": start_date.isoformat(),
                "status": EVENT_PENDING,
                "created_at": now_text,
                "resolved_at": "",
                "transaction_id": "",
                "skip_reason": "",
                "source": "dca_plan_materialization",
            }
            events.append(event)
            event_index[event_id] = event
            created_events += 1
            changed = True

    next_cursor = max(materialized_date, today_date)
    if next_cursor.isoformat() != str(plan.get("materialized_through") or ""):
        plan["materialized_through"] = next_cursor.isoformat()
        changed = True
    if _refresh_last_record_date(holding, plan_id):
        changed = True
    if changed:
        plan["updated_at"] = now_text
    return {"changed": changed, "migrated": migrated, "created_events": created_events}


def _manager_read_lock(manager):
    read_lock = getattr(manager, "read_lock", None)
    return read_lock if read_lock is not None else manager.transaction_lock


def _normalize_plan_inputs(code, name, amount, start_date, enabled, frequency, day_of_week, day_of_month):
    code = _required_text(code, "invalid_plan", "基金代码不能为空")
    start = _strict_date(start_date, "invalid_start_date", "定投开始日期无效")
    frequency = _required_text(
        frequency or "daily", "invalid_frequency", "定投频率无效"
    ).lower()
    if frequency not in {"daily", "weekly", "monthly"}:
        raise DCAServiceError("invalid_frequency", "定投频率无效")
    amount_value = _positive_quantized_float(
        amount, _MONEY_QUANTUM, "invalid_plan", "定投金额必须是有限正数"
    )
    week_value = (
        _strict_integer(day_of_week, "invalid_plan", "每周定投日期无效")
        if frequency == "weekly"
        else 1
    )
    month_value = (
        _strict_integer(day_of_month, "invalid_plan", "每月定投日期无效")
        if frequency == "monthly"
        else 1
    )
    if frequency == "weekly" and not 0 <= week_value <= 6:
        raise DCAServiceError("invalid_plan", "每周定投日期无效")
    if frequency == "monthly" and not 1 <= month_value <= 31:
        raise DCAServiceError("invalid_plan", "每月定投日期无效")
    return {
        "code": code,
        "name": _optional_text(name, "invalid_plan", "基金名称无效") or ("基金" + code),
        "amount": amount_value,
        "start_date": start.isoformat(),
        "enabled": _strict_bool(enabled, "invalid_enabled", "定投启停状态无效"),
        "frequency": frequency,
        "day_of_week": week_value,
        "day_of_month": month_value,
    }


def _normalize_confirmation(event, actual_date, actual_amount, actual_nav, actual_shares, today_date):
    actual = _strict_date(actual_date, "invalid_actual_date", "实际成交日期无效")
    scheduled = _strict_date(
        event.get("scheduled_date"), "invalid_scheduled_date", "计划日期无效",
    )
    if actual < scheduled or actual > today_date:
        raise DCAServiceError(
            "actual_date_out_of_range", "实际成交日必须介于计划日和今天之间",
        )
    amount = _positive_quantized_decimal(
        actual_amount,
        _MONEY_QUANTUM,
        "invalid_amount",
        "实际成交金额必须是有限正数",
    )

    nav_supplied = _is_supplied(actual_nav)
    shares_supplied = _is_supplied(actual_shares)
    if not nav_supplied and not shares_supplied:
        raise DCAServiceError("nav_or_shares_required", "成交净值和确认份额至少填写一项")

    nav = (
        _positive_quantized_decimal(
            actual_nav, _UNIT_QUANTUM, "invalid_nav", "成交净值必须是有限正数"
        )
        if nav_supplied
        else None
    )
    shares = (
        _positive_quantized_decimal(
            actual_shares,
            _UNIT_QUANTUM,
            "invalid_shares",
            "确认份额必须是有限正数",
        )
        if shares_supplied else None
    )
    if nav is not None and shares is not None:
        confirmation_mode = "nav_and_shares"
        expected_amount = _quantize_decimal(
            _decimal_multiply(nav, shares),
            _MONEY_QUANTUM,
            "amount_nav_shares_mismatch",
            "成交金额与净值、份额不一致",
        )
        if expected_amount != amount:
            raise DCAServiceError(
                "amount_nav_shares_mismatch", "成交金额与净值、份额不一致",
            )
    elif nav is not None:
        confirmation_mode = "nav"
        shares = _positive_quantized_decimal(
            _decimal_divide(amount, nav),
            _UNIT_QUANTUM,
            "invalid_shares",
            "按成交金额和净值计算出的份额无效",
        )
    else:
        confirmation_mode = "shares"
        nav = _positive_quantized_decimal(
            _decimal_divide(amount, shares),
            _UNIT_QUANTUM,
            "invalid_nav",
            "按成交金额和份额计算出的净值无效",
        )

    return {
        "actual_date": actual.isoformat(),
        "actual_amount": _decimal_to_float(amount, "invalid_amount", "实际成交金额无效"),
        "actual_nav": _decimal_to_float(nav, "invalid_nav", "成交净值无效"),
        "actual_shares": _decimal_to_float(shares, "invalid_shares", "确认份额无效"),
        "confirmation_mode": confirmation_mode,
    }


def _ledger_preview(holding, normalized):
    if not isinstance(holding, dict):
        raise DCAServiceError("invalid_holding", "持仓数据无效")
    before_cost = _non_negative_quantized_decimal(
        holding.get("cost", 0), _MONEY_QUANTUM, "invalid_holding", "持仓成本数据无效"
    )
    before_shares = _non_negative_quantized_decimal(
        holding.get("shares", 0), _UNIT_QUANTUM, "invalid_holding", "持仓份额数据无效"
    )
    _validate_entry_nav(holding.get("entry_nav", 0))
    actual_amount = _positive_quantized_decimal(
        normalized.get("actual_amount"),
        _MONEY_QUANTUM,
        "invalid_amount",
        "实际成交金额无效",
    )
    actual_shares = _positive_quantized_decimal(
        normalized.get("actual_shares"),
        _UNIT_QUANTUM,
        "invalid_shares",
        "确认份额无效",
    )
    after_cost = _quantize_decimal(
        _decimal_add(before_cost, actual_amount),
        _MONEY_QUANTUM,
        "holding_overflow",
        "成交后持仓成本超出可保存范围",
    )
    after_shares = _quantize_decimal(
        _decimal_add(before_shares, actual_shares),
        _UNIT_QUANTUM,
        "holding_overflow",
        "成交后持仓份额超出可保存范围",
    )
    before_avg_nav = (
        _quantize_decimal(
            _decimal_divide(before_cost, before_shares),
            _UNIT_QUANTUM,
            "invalid_holding",
            "持仓平均成本计算失败",
        )
        if before_shares > 0
        else Decimal("0")
    )
    after_avg_nav = _quantize_decimal(
        _decimal_divide(after_cost, after_shares),
        _UNIT_QUANTUM,
        "holding_overflow",
        "成交后平均成本计算失败",
    )
    return {
        "before_cost": _decimal_to_float(before_cost, "invalid_holding", "持仓成本数据无效"),
        "before_shares": _decimal_to_float(before_shares, "invalid_holding", "持仓份额数据无效"),
        "before_avg_nav": _decimal_to_float(before_avg_nav, "invalid_holding", "持仓平均成本无效"),
        "after_cost": _decimal_to_float(after_cost, "holding_overflow", "成交后持仓成本无效"),
        "after_shares": _decimal_to_float(after_shares, "holding_overflow", "成交后持仓份额无效"),
        "after_avg_nav": _decimal_to_float(after_avg_nav, "holding_overflow", "成交后平均成本无效"),
    }


def _stored_confirmation_matches(event, normalized, note):
    return (
        str(event.get("actual_date") or "") == normalized["actual_date"]
        and _positive_quantized_float(
            event.get("actual_amount"), _MONEY_QUANTUM, "invalid_event_store", "成交事项金额无效"
        ) == normalized["actual_amount"]
        and _positive_quantized_float(
            event.get("actual_nav"), _UNIT_QUANTUM, "invalid_event_store", "成交事项净值无效"
        ) == normalized["actual_nav"]
        and _positive_quantized_float(
            event.get("actual_shares"), _UNIT_QUANTUM, "invalid_event_store", "成交事项份额无效"
        ) == normalized["actual_shares"]
        and str(event.get("confirmation_mode") or "") == normalized["confirmation_mode"]
        and str(event.get("note") or "").strip() == str(note or "").strip()
    )


def _confirmed_result(event, idempotent):
    return {
        "ok": True,
        "idempotent": bool(idempotent),
        "event_id": str(event.get("event_id") or ""),
        "transaction_id": str(event.get("transaction_id") or ""),
        "status": EVENT_CONFIRMED,
        "actual_date": str(event.get("actual_date") or ""),
        "actual_amount": event.get("actual_amount"),
        "actual_nav": event.get("actual_nav"),
        "actual_shares": event.get("actual_shares"),
        "confirmation_mode": str(event.get("confirmation_mode") or ""),
    }


def _refresh_last_record_date(holding, plan_id):
    plan = holding.get("dca_plan")
    if not isinstance(plan, dict) or str(plan.get("plan_id") or "") != str(plan_id or ""):
        return False
    baseline = str(plan.get("legacy_handled_through") or "")
    cursor = (
        _strict_date(baseline, "invalid_legacy_cursor", "定投历史处理日期无效")
        if baseline
        else None
    )
    events = sorted(
        [
            event for event in holding.get("dca_events", [])
            if isinstance(event, dict) and str(event.get("plan_id") or "") == str(plan_id or "")
        ],
        key=lambda item: str(item.get("scheduled_date") or ""),
    )
    for event in events:
        scheduled = _strict_date(
            event.get("scheduled_date"), "invalid_event_store", "定投事项计划日期无效"
        )
        if cursor is not None and scheduled <= cursor:
            continue
        if event.get("status") not in TERMINAL_EVENT_STATUSES:
            break
        cursor = scheduled
    next_value = cursor.isoformat() if cursor else ""
    if str(plan.get("last_record_date") or "") == next_value:
        return False
    plan["last_record_date"] = next_value
    return True


def _find_unique_event(portfolio, event_id):
    matches = []
    for holding in portfolio:
        events = holding.get("dca_events", [])
        for event in events:
            if str(event.get("event_id") or "").strip() == event_id:
                matches.append((holding, event))
    if len(matches) > 1:
        raise DCAServiceError("duplicate_event_id", "定投确认事项标识重复，已停止处理")
    return matches[0] if matches else None


def _list_events_from_portfolio(portfolio, *, status=None, plan_id=None, code=None):
    rows = []
    code_filter = str(code).strip() if code is not None else None
    plan_filter = str(plan_id).strip() if plan_id is not None else None
    for holding in portfolio:
        holding_code = str(holding.get("code") or "").strip()
        if code_filter is not None and holding_code != code_filter:
            continue
        plan = holding.get("dca_plan") if isinstance(holding.get("dca_plan"), dict) else {}
        events = holding.get("dca_events", [])
        for event in events:
            if status is not None and str(event.get("status") or "") != str(status):
                continue
            if plan_filter is not None and str(event.get("plan_id") or "") != plan_filter:
                continue
            row = copy.deepcopy(event)
            row["code"] = holding_code
            row["name"] = str(row.get("name") or holding.get("name") or holding_code)
            row["last_record_date"] = str(plan.get("last_record_date") or "")
            rows.append(row)
    rows.sort(key=lambda item: (
        str(item.get("scheduled_date") or ""),
        str(item.get("code") or ""),
        str(item.get("event_id") or ""),
    ))
    return rows


def _legacy_plan_id(code, plan):
    signature = "|".join([
        str(code or "").strip(),
        str(plan.get("start_date") or ""),
        str(plan.get("frequency") or "daily"),
        str(plan.get("day_of_week", 1)),
        str(plan.get("day_of_month", 1)),
    ])
    return "dca_plan_legacy_" + uuid.uuid5(_LEGACY_PLAN_NAMESPACE, signature).hex


def _legacy_handled_through(plan, records):
    candidates = []
    last_record = plan.get("last_record_date")
    if _is_supplied(last_record):
        candidates.append(_strict_date(
            last_record,
            "invalid_last_record_date",
            "定投最后处理日期无效",
        ))
    for record in records:
        value = record.get("scheduled_date") or record.get("date")
        if not _is_supplied(value):
            continue
        candidates.append(_strict_date(
            value,
            "invalid_record_store",
            "定投流水日期无效",
        ))
    return max(candidates).isoformat() if candidates else ""


def _event_id(plan_id, scheduled_date):
    return str(plan_id) + ":" + str(scheduled_date)


def _iter_schedule_dates(start_date, end_date, frequency, day_of_week, day_of_month):
    if start_date > end_date:
        return
    current = start_date
    while current <= end_date:
        scheduled = frequency == "daily"
        if frequency == "weekly":
            scheduled = current.weekday() == day_of_week
        elif frequency == "monthly":
            last_day = calendar.monthrange(current.year, current.month)[1]
            scheduled = current.day == min(day_of_month, last_day)
        if scheduled:
            yield current
        if current == end_date:
            break
        current += timedelta(days=1)


def _strict_date(value, error_code, message):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        text = str(value if value is not None else "").strip()
    except Exception:
        raise DCAServiceError(error_code, message)
    if not _DATE_PATTERN.fullmatch(text):
        raise DCAServiceError(error_code, message)
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        raise DCAServiceError(error_code, message)


def _optional_date(value):
    if value is None or str(value).strip() == "":
        return None
    try:
        return _strict_date(value, "invalid_date", "日期无效")
    except DCAServiceError:
        return None


def _normalize_now(value):
    if value is None:
        return datetime.now().astimezone().isoformat(timespec="seconds")
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    try:
        text = str(value if value is not None else "").strip()
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        raise DCAServiceError("invalid_now", "处理时间无效")
    return parsed.isoformat(timespec="seconds")


def _finite_decimal(value, error_code, message):
    try:
        number = Decimal(str(value).strip())
    except (DecimalException, InvalidOperation, TypeError, ValueError):
        raise DCAServiceError(error_code, message)
    if not number.is_finite():
        raise DCAServiceError(error_code, message)
    try:
        converted = float(number)
    except (OverflowError, TypeError, ValueError):
        raise DCAServiceError(error_code, message)
    if not math.isfinite(converted):
        raise DCAServiceError(error_code, message)
    return number


def _positive_quantized_decimal(value, quantum, error_code, message):
    number = _finite_decimal(value, error_code, message)
    if number <= 0:
        raise DCAServiceError(error_code, message)
    rounded = _quantize_decimal(number, quantum, error_code, message)
    if rounded <= 0:
        raise DCAServiceError(error_code, message)
    return rounded


def _non_negative_quantized_decimal(value, quantum, error_code, message):
    number = _finite_decimal(value, error_code, message)
    if number < 0:
        raise DCAServiceError(error_code, message)
    rounded = _quantize_decimal(number, quantum, error_code, message)
    if rounded < 0:
        raise DCAServiceError(error_code, message)
    return rounded


def _positive_quantized_float(value, quantum, error_code, message):
    return _decimal_to_float(
        _positive_quantized_decimal(value, quantum, error_code, message),
        error_code,
        message,
    )


def _quantize_decimal(number, quantum, error_code, message):
    try:
        integer_digits = max(number.adjusted() + 1, 1) if number else 1
        decimal_places = max(-quantum.as_tuple().exponent, 0)
        precision = max(28, len(number.as_tuple().digits), integer_digits + decimal_places + 4)
        with localcontext() as context:
            context.prec = precision
            rounded = number.quantize(quantum, rounding=ROUND_HALF_UP)
    except (DecimalException, OverflowError, TypeError, ValueError):
        raise DCAServiceError(error_code, message)
    if not rounded.is_finite():
        raise DCAServiceError(error_code, message)
    _decimal_to_float(rounded, error_code, message)
    return rounded


def _decimal_to_float(number, error_code, message):
    try:
        result = float(number)
    except (OverflowError, TypeError, ValueError):
        raise DCAServiceError(error_code, message)
    if not math.isfinite(result):
        raise DCAServiceError(error_code, message)
    return result


def _decimal_add(left, right):
    try:
        with localcontext() as context:
            context.prec = _calculation_precision(left, right)
            return left + right
    except DecimalException:
        raise DCAServiceError("holding_overflow", "持仓数据计算失败")


def _decimal_multiply(left, right):
    try:
        with localcontext() as context:
            context.prec = _calculation_precision(left, right)
            return left * right
    except DecimalException:
        raise DCAServiceError("invalid_confirmation", "成交数据计算失败")


def _decimal_divide(left, right):
    if right == 0:
        raise DCAServiceError("invalid_confirmation", "成交数据不能除以零")
    try:
        with localcontext() as context:
            context.prec = _calculation_precision(left, right)
            return left / right
    except DecimalException:
        raise DCAServiceError("invalid_confirmation", "成交数据计算失败")


def _calculation_precision(*numbers):
    digit_count = sum(len(number.as_tuple().digits) for number in numbers)
    integer_digits = sum(max(number.adjusted() + 1, 1) for number in numbers if number)
    return max(50, digit_count + 16, integer_digits + 16)


def _required_text(value, error_code, message):
    try:
        text = str(value if value is not None else "").strip()
    except Exception:
        raise DCAServiceError(error_code, message)
    if not text:
        raise DCAServiceError(error_code, message)
    return text


def _optional_text(value, error_code, message):
    if value is None:
        return ""
    try:
        return str(value).strip()
    except Exception:
        raise DCAServiceError(error_code, message)


def _strict_bool(value, error_code, message):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in {0, 1}:
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1"}:
            return True
        if normalized in {"false", "0"}:
            return False
    raise DCAServiceError(error_code, message)


def _strict_integer(value, error_code, message):
    if isinstance(value, bool):
        raise DCAServiceError(error_code, message)
    number = _finite_decimal(value, error_code, message)
    if number != number.to_integral_value():
        raise DCAServiceError(error_code, message)
    try:
        return int(number)
    except (OverflowError, TypeError, ValueError):
        raise DCAServiceError(error_code, message)


def _is_supplied(value):
    if value is None:
        return False
    try:
        return str(value).strip() != ""
    except Exception:
        return True


def _plan_amount_source(plan):
    if "amount" in plan and _is_supplied(plan.get("amount")):
        return plan.get("amount")
    if "daily_amount" in plan and _is_supplied(plan.get("daily_amount")):
        return plan.get("daily_amount")
    raise DCAServiceError("invalid_plan", "定投计划金额无效")


def _day_before(value):
    try:
        return value - timedelta(days=1)
    except (OverflowError, TypeError):
        raise DCAServiceError("invalid_start_date", "定投开始日期过早")


def _normalize_status_filter(status):
    if status is None:
        return None
    normalized = _required_text(status, "invalid_status", "定投事项状态筛选值无效").lower()
    if normalized not in _VALID_EVENT_STATUSES:
        raise DCAServiceError("invalid_status", "定投事项状态筛选值无效")
    return normalized


def _validate_portfolio_container(portfolio):
    if not isinstance(portfolio, list) or not all(isinstance(item, dict) for item in portfolio):
        raise DCAServiceError("invalid_portfolio", "持仓账本数据无效")
    seen_codes = set()
    for holding in portfolio:
        code = _required_text(holding.get("code"), "invalid_portfolio", "持仓缺少基金代码")
        if code in seen_codes:
            raise DCAServiceError("duplicate_holding", "同一基金存在重复持仓，已停止处理")
        seen_codes.add(code)


def _validate_or_create_event_store(holding):
    if "dca_events" not in holding or holding.get("dca_events") is None:
        holding["dca_events"] = []
    events = holding.get("dca_events")
    if not isinstance(events, list) or not all(isinstance(item, dict) for item in events):
        raise DCAServiceError("invalid_event_store", "定投确认事项数据无效")


def _find_holding_by_code(portfolio, code):
    matches = [
        holding
        for holding in portfolio
        if str(holding.get("code") or "").strip() == code
    ]
    if len(matches) > 1:
        raise DCAServiceError("duplicate_holding", "同一基金存在重复持仓，已停止处理")
    return matches[0] if matches else None


def _validate_portfolio_event_uniqueness(portfolio):
    seen_event_ids = set()
    plan_owners = {}
    transaction_owners = {}
    for holding in portfolio:
        code = str(holding.get("code") or "").strip()
        plan = holding.get("dca_plan")
        if plan is not None:
            if not isinstance(plan, dict):
                raise DCAServiceError("invalid_plan", "定投计划数据无效")
            plan_id = str(plan.get("plan_id") or "").strip()
            if plan_id:
                owner = plan_owners.setdefault(plan_id, code)
                if owner != code:
                    raise DCAServiceError("duplicate_plan_id", "定投计划标识重复，已停止处理")
        events = holding.get("dca_events", [])
        if not isinstance(events, list) or not all(isinstance(item, dict) for item in events):
            raise DCAServiceError("invalid_event_store", "定投确认事项数据无效")
        for event in events:
            _validate_event_shape(event, expected_code=code)
            event_id = str(event.get("event_id") or "").strip()
            if event_id in seen_event_ids:
                raise DCAServiceError("duplicate_event_id", "定投确认事项标识重复，已停止处理")
            seen_event_ids.add(event_id)
            plan_id = str(event.get("plan_id") or "").strip()
            owner = plan_owners.setdefault(plan_id, code)
            if owner != code:
                raise DCAServiceError("duplicate_plan_id", "定投计划标识重复，已停止处理")
            transaction_id = str(event.get("transaction_id") or "").strip()
            if transaction_id:
                transaction_owners[transaction_id] = event_id
        for key in ("dca_records", "execution_records"):
            records = holding.get(key, [])
            if records is None:
                raise DCAServiceError("invalid_record_store", "定投关联流水数据无效")
            if not isinstance(records, list) or not all(isinstance(item, dict) for item in records):
                raise DCAServiceError("invalid_record_store", "定投关联流水数据无效")
            for record in records:
                transaction_id = str(record.get("transaction_id") or "").strip()
                if not transaction_id.startswith("dca_txn_"):
                    continue
                event_id = str(record.get("event_id") or "").strip()
                if not event_id or (
                        transaction_id in transaction_owners
                        and transaction_owners[transaction_id] != event_id):
                    raise DCAServiceError("ledger_inconsistent", "定投交易流水关联事项不一致")
                transaction_owners.setdefault(transaction_id, event_id)


def _validate_event_shape(event, expected_code=None):
    if not isinstance(event, dict):
        raise DCAServiceError("invalid_event_store", "定投确认事项数据无效")
    event_id = _required_text(
        event.get("event_id"), "invalid_event_store", "定投确认事项缺少标识"
    )
    plan_id = _required_text(
        event.get("plan_id"), "invalid_event_store", "定投确认事项缺少计划标识"
    )
    scheduled = _strict_date(
        event.get("scheduled_date"), "invalid_event_store", "定投确认事项计划日期无效"
    )
    if event_id != _event_id(plan_id, scheduled.isoformat()):
        raise DCAServiceError("invalid_event_store", "定投确认事项标识与计划日期不一致")
    event_code = _required_text(
        event.get("code"), "invalid_event_store", "定投确认事项缺少基金代码"
    )
    if expected_code is not None and event_code != str(expected_code).strip():
        raise DCAServiceError("invalid_event_store", "定投确认事项基金代码不一致")
    _positive_quantized_decimal(
        event.get("planned_amount"),
        _MONEY_QUANTUM,
        "invalid_event_store",
        "定投确认事项计划金额无效",
    )
    frequency = str(event.get("frequency") or "").strip().lower()
    if frequency not in {"daily", "weekly", "monthly"}:
        raise DCAServiceError("invalid_event_store", "定投确认事项频率无效")
    event_start = _strict_date(
        event.get("start_date"), "invalid_event_store", "定投确认事项开始日期无效"
    )
    if scheduled < event_start:
        raise DCAServiceError("invalid_event_store", "定投确认事项早于计划开始日期")
    status = str(event.get("status") or "")
    if status not in _VALID_EVENT_STATUSES:
        raise DCAServiceError("invalid_event_store", "定投确认事项状态无效")
    transaction_id = str(event.get("transaction_id") or "").strip()
    if status == EVENT_PENDING:
        if transaction_id:
            raise DCAServiceError("invalid_event_store", "待确认事项不应包含交易流水号")
        if any(_is_supplied(event.get(key)) for key in (
                "actual_date", "actual_amount", "actual_nav", "actual_shares", "confirmation_mode")):
            raise DCAServiceError("invalid_event_store", "待确认事项包含未完成的成交数据")
        return
    if status == EVENT_SKIPPED:
        if transaction_id:
            raise DCAServiceError("invalid_event_store", "未执行事项不应包含交易流水号")
        if any(_is_supplied(event.get(key)) for key in (
                "actual_date", "actual_amount", "actual_nav", "actual_shares", "confirmation_mode")):
            raise DCAServiceError("invalid_event_store", "未执行事项不应包含成交数据")
        return
    if not transaction_id:
        raise DCAServiceError("invalid_event_store", "已确认事项缺少交易流水号")
    actual = _strict_date(
        event.get("actual_date"), "invalid_event_store", "已确认事项成交日期无效"
    )
    if actual < scheduled:
        raise DCAServiceError("invalid_event_store", "已确认事项成交日期早于计划日期")
    _stored_confirmation_values(event)


def _stored_confirmation_values(event):
    amount = _positive_quantized_decimal(
        event.get("actual_amount"), _MONEY_QUANTUM, "invalid_event_store", "已确认事项金额无效"
    )
    nav = _positive_quantized_decimal(
        event.get("actual_nav"), _UNIT_QUANTUM, "invalid_event_store", "已确认事项净值无效"
    )
    shares = _positive_quantized_decimal(
        event.get("actual_shares"), _UNIT_QUANTUM, "invalid_event_store", "已确认事项份额无效"
    )
    mode = str(event.get("confirmation_mode") or "")
    if mode not in {"nav", "shares", "nav_and_shares"}:
        raise DCAServiceError("invalid_event_store", "已确认事项确认方式无效")
    if mode == "nav_and_shares":
        expected_amount = _quantize_decimal(
            _decimal_multiply(nav, shares),
            _MONEY_QUANTUM,
            "invalid_event_store",
            "已确认事项成交数据不一致",
        )
        if expected_amount != amount:
            raise DCAServiceError("invalid_event_store", "已确认事项成交数据不一致")
    return amount, nav, shares, mode


def _validate_holding_ledger_stores(holding, create_missing=False):
    for key, label in (("dca_records", "定投流水"), ("execution_records", "执行流水")):
        if key not in holding and create_missing:
            holding[key] = []
        records = holding.get(key, [])
        if not isinstance(records, list) or not all(isinstance(item, dict) for item in records):
            raise DCAServiceError("invalid_record_store", label + "数据无效，未写入")


def _ensure_event_has_no_ledger_records(holding, event_id):
    for key in ("dca_records", "execution_records"):
        if any(str(item.get("event_id") or "").strip() == event_id for item in holding[key]):
            raise DCAServiceError("ledger_inconsistent", "待确认事项已存在关联流水，已停止重复写入")


def _validate_confirmed_event_integrity(holding, event):
    _validate_holding_ledger_stores(holding, create_missing=False)
    event_id = str(event.get("event_id") or "").strip()
    transaction_id = str(event.get("transaction_id") or "").strip()
    dca_matches = [
        item for item in holding.get("dca_records", [])
        if str(item.get("event_id") or "").strip() == event_id
    ]
    execution_matches = [
        item for item in holding.get("execution_records", [])
        if str(item.get("event_id") or "").strip() == event_id
    ]
    if len(dca_matches) != 1 or len(execution_matches) != 1:
        raise DCAServiceError("ledger_inconsistent", "已确认事项与本地流水不一致")
    for record in dca_matches + execution_matches:
        if str(record.get("transaction_id") or "").strip() != transaction_id:
            raise DCAServiceError("ledger_inconsistent", "已确认事项交易流水号不一致")
        if str(record.get("plan_id") or "") != str(event.get("plan_id") or ""):
            raise DCAServiceError("ledger_inconsistent", "已确认事项计划标识不一致")
        if str(record.get("scheduled_date") or "") != str(event.get("scheduled_date") or ""):
            raise DCAServiceError("ledger_inconsistent", "已确认事项计划日期不一致")
        if str(record.get("date") or "") != str(event.get("actual_date") or ""):
            raise DCAServiceError("ledger_inconsistent", "已确认事项成交日期不一致")
        if str(record.get("confirmation_mode") or "") != str(event.get("confirmation_mode") or ""):
            raise DCAServiceError("ledger_inconsistent", "已确认事项确认方式不一致")
        if str(record.get("note") or "").strip() != str(event.get("note") or "").strip():
            raise DCAServiceError("ledger_inconsistent", "已确认事项备注不一致")
        if record.get("source") != CONFIRMATION_SOURCE:
            raise DCAServiceError("ledger_inconsistent", "已确认事项流水来源无效")
        for record_key, event_key, quantum in (
                ("amount", "actual_amount", _MONEY_QUANTUM),
                ("nav", "actual_nav", _UNIT_QUANTUM),
                ("shares", "actual_shares", _UNIT_QUANTUM)):
            record_value = _positive_quantized_decimal(
                record.get(record_key), quantum, "ledger_inconsistent", "已确认事项流水数值无效"
            )
            event_value = _positive_quantized_decimal(
                event.get(event_key), quantum, "invalid_event_store", "已确认事项数值无效"
            )
            if record_value != event_value:
                raise DCAServiceError("ledger_inconsistent", "已确认事项流水数值不一致")
    if dca_matches[0].get("status") != EVENT_CONFIRMED or dca_matches[0].get("type") != "confirmed_dca":
        raise DCAServiceError("ledger_inconsistent", "定投流水类型无效")
    execution = execution_matches[0]
    if (
            execution.get("status") != EVENT_CONFIRMED
            or execution.get("kind") != "dca"
            or execution.get("type") != "dca_confirmation"):
        raise DCAServiceError("ledger_inconsistent", "执行流水类型无效")


def _new_plan_id(portfolio):
    existing = set()
    for holding in portfolio:
        plan = holding.get("dca_plan")
        if isinstance(plan, dict) and plan.get("plan_id"):
            existing.add(str(plan.get("plan_id")))
        for event in holding.get("dca_events", []):
            if isinstance(event, dict) and event.get("plan_id"):
                existing.add(str(event.get("plan_id")))
    while True:
        candidate = "dca_plan_" + uuid.uuid4().hex
        if candidate not in existing:
            return candidate


def _new_transaction_id(portfolio):
    existing = set()
    for holding in portfolio:
        for key in ("dca_events", "dca_records", "execution_records"):
            records = holding.get(key, [])
            if not isinstance(records, list):
                continue
            for record in records:
                if isinstance(record, dict) and record.get("transaction_id"):
                    existing.add(str(record.get("transaction_id")))
    while True:
        candidate = "dca_txn_" + uuid.uuid4().hex
        if candidate not in existing:
            return candidate


def _validate_entry_nav(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return
    _non_negative_quantized_decimal(
        value, _UNIT_QUANTUM, "invalid_holding", "持仓入场净值数据无效"
    )


def _entry_nav_is_empty(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return True
    number = _non_negative_quantized_decimal(
        value, _UNIT_QUANTUM, "invalid_holding", "持仓入场净值数据无效"
    )
    return number == 0


def _persist_or_restore(manager, before):
    try:
        manager.save_portfolio()
        return {"ok": True}
    except Exception:
        memory_restored = _restore_memory(manager, before)
        rollback_failed = False
        try:
            manager.save_portfolio()
        except Exception:
            rollback_failed = True
        message = "定投确认数据保存失败，已恢复原账本。"
        if not memory_restored and rollback_failed:
            message = "定投确认数据保存失败，且内存与磁盘账本恢复失败"
        elif not memory_restored:
            message = "定投确认数据保存失败，磁盘账本已恢复但内存恢复失败"
        elif rollback_failed:
            message = "定投确认数据保存失败，内存已恢复但磁盘账本恢复失败"
        return _error(
            "persist_failed",
            message,
            rollback_failed=rollback_failed,
            memory_restored=memory_restored,
        )


def _restore_memory(manager, before):
    try:
        manager.portfolio = copy.deepcopy(before)
        return True
    except Exception:
        return False


def _internal_error(message):
    return _error("internal_error", message)


def _error(error_code, message, conflict=False, **extra):
    return {
        "ok": False,
        "error_code": str(error_code),
        "error": str(message),
        "conflict": bool(conflict),
        **extra,
    }
