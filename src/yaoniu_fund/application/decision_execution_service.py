"""Consistency-safe handling for user-confirmed AI decisions.

The Streamlit UI must not persist an ``executed`` history row before the local
portfolio write-back succeeds.  This module keeps that ordering in one place
and compensates the portfolio change if history persistence fails.

Write-back requires user-provided trade facts (NAV and/or shares). Market
NAV is never used to invent a fill. Same payload + transaction_id retries are
idempotent; conflicting payloads are rejected.
"""

from __future__ import annotations

import copy
import math
import threading
import uuid
from contextlib import ExitStack
from datetime import datetime

from yaoniu_fund.domain.ledger_math import LedgerMathError, payload_fingerprint, resolve_amount_nav_shares

_EXECUTION_LOCK = threading.Lock()
_MONEY_ACTION_KINDS = {
    "stop_loss", "take_profit", "drawdown", "sell", "reduce",
    "add", "dca", "buy_new", "trial_buy", "watch_buy",
}
_WRITEBACK_KINDS = {
    "stop_loss", "take_profit", "drawdown", "sell", "reduce",
    "add", "buy_new", "trial_buy", "watch_buy",
}


def build_decision_execution_intent(
    action,
    executed_amount,
    *,
    actual_nav=None,
    actual_shares=None,
    decision_id="",
    nonce=0,
):
    """Build a stable UI write-back intent for safe retries.

    The same daily action and normalized trade facts produce the same transaction
    ID across AI cache refreshes, Streamlit reruns and browser sessions.  A later,
    economically distinct trade can opt into a new intent by incrementing the
    explicit nonce instead of relying on an accidental double click.
    """
    action = action or {}
    kind = str(action.get("kind") or "").strip()
    code = str(action.get("code") or "").strip()
    if kind not in _WRITEBACK_KINDS or not code:
        return {
            "ok": False,
            "error": "成交意图缺少可写回的基金或动作类型。",
            "error_code": "invalid_execution_intent",
        }
    try:
        normalized_nonce = int(nonce)
    except (TypeError, ValueError):
        return {
            "ok": False,
            "error": "成交意图序号无效。",
            "error_code": "invalid_execution_intent_nonce",
        }
    if isinstance(nonce, bool) or normalized_nonce < 0:
        return {
            "ok": False,
            "error": "成交意图序号无效。",
            "error_code": "invalid_execution_intent_nonce",
        }
    try:
        facts = resolve_amount_nav_shares(executed_amount, actual_nav, actual_shares)
    except LedgerMathError as exc:
        return {"ok": False, "error": exc.message, "error_code": exc.error_code}

    fingerprint = payload_fingerprint(
        kind,
        code,
        facts["amount"],
        facts["nav"],
        facts["shares"],
        facts["mode"],
    )
    batch = str(decision_id or "").strip()
    if batch:
        try:
            batch = datetime.fromisoformat(batch.replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            pass
    else:
        batch = datetime.now().astimezone().date().isoformat()
    action_identity = "|".join(("daily:" + batch, kind, code))
    scope_id = uuid.uuid5(uuid.NAMESPACE_URL, "yaoniu-fund:writeback:" + action_identity).hex
    transaction_id = "exec_ui_" + uuid.uuid5(
        uuid.NAMESPACE_URL,
        scope_id + "|" + fingerprint + "|" + str(normalized_nonce),
    ).hex
    return {
        "ok": True,
        "transaction_id": transaction_id,
        "payload_fingerprint": fingerprint,
        "state_key": "advisor_writeback_nonce_" + scope_id,
        "nonce": normalized_nonce,
        "facts": facts,
    }


def persist_decision_handling(
    action,
    user_action,
    executed_amount=0.0,
    user_note="",
    portfolio_total=0.0,
    writeback=False,
    portfolio_manager=None,
    history_manager=None,
    now=None,
    actual_nav=None,
    actual_shares=None,
    transaction_id=None,
):
    """Persist one user handling result without leaving a false executed row.

    Non-executed actions, and executions where the user deliberately disables
    local write-back, only append history.  For an execution with write-back,
    the portfolio is updated first and history is appended only after success.
    If history persistence then fails, the in-memory portfolio snapshot is
    restored and saved back as compensation.
    """
    action = action or {}
    action_key = str(user_action or "").strip()
    amount = _to_float(executed_amount)
    timestamp = str(now or datetime.now().astimezone().isoformat(timespec="seconds"))
    kind = str(action.get("kind") or "").strip()
    code = str(action.get("code") or "").strip()

    if history_manager is None:
        from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager

        history_manager = DecisionActionHistoryManager()

    wants_writeback = bool(
        action_key == "executed"
        and writeback
        and amount > 0
    )

    if (
        action_key == "executed"
        and kind in _MONEY_ACTION_KINDS
        and amount <= 0
    ):
        return {
            "ok": False,
            "duplicate": False,
            "record": None,
            "applied": None,
            "error": "实际执行金额必须大于 0，未保存处理记录。",
            "error_code": "invalid_amount",
        }

    if action_key == "executed" and writeback and kind == "dca":
        return {
            "ok": False,
            "duplicate": False,
            "record": None,
            "applied": None,
            "error": "定投成交必须在定投确认中心按计划日核对，未写回持仓。",
            "error_code": "dca_confirmation_required",
        }

    # Keep original user trade inputs for apply(); only validate/fingerprint here.
    user_nav = actual_nav
    user_shares = actual_shares
    if wants_writeback and kind in _WRITEBACK_KINDS:
        try:
            facts = resolve_amount_nav_shares(amount, user_nav, user_shares)
        except LedgerMathError as exc:
            return {
                "ok": False,
                "duplicate": False,
                "record": None,
                "applied": None,
                "error": exc.message,
                "error_code": exc.error_code,
            }
        amount = facts["amount"]
        confirmation_mode = facts["mode"]
        fingerprint = payload_fingerprint(
            kind, code, facts["amount"], facts["nav"], facts["shares"], confirmation_mode,
        )
    else:
        confirmation_mode = ""
        fingerprint = ""

    txn = str(transaction_id or "").strip()
    if wants_writeback and not txn:
        txn = "exec_txn_" + uuid.uuid4().hex

    with ExitStack() as stack:
        stack.enter_context(_EXECUTION_LOCK)
        if wants_writeback and portfolio_manager is not None:
            manager_lock = getattr(portfolio_manager, "transaction_lock", None)
            if manager_lock is not None:
                stack.enter_context(manager_lock)

        try:
            if wants_writeback:
                # Validate that history is readable before mutating the ledger.
                history_manager.list_records(fund_code=code, user_action=action_key)
            elif _has_same_day_record(history_manager, action, action_key, timestamp):
                return {
                    "ok": False,
                    "duplicate": True,
                    "record": None,
                    "applied": None,
                    "error": "今天已经保存过相同的处理动作了。",
                    "error_code": "same_day_duplicate",
                }
        except Exception as exc:
            return {
                "ok": False,
                "duplicate": False,
                "record": None,
                "applied": None,
                "error": "处理记录读取失败，未执行写回：" + str(exc)[:160],
                "error_code": "history_read_failed",
            }

        if not wants_writeback:
            try:
                record = history_manager.add_record(
                    action,
                    user_action=action_key,
                    executed_amount=amount,
                    user_note=user_note,
                    portfolio_total=portfolio_total,
                    now=timestamp,
                )
            except Exception as exc:
                return {
                    "ok": False,
                    "duplicate": False,
                    "record": None,
                    "applied": None,
                    "error": "处理记录保存失败：" + str(exc)[:160],
                    "error_code": "history_save_failed",
                }
            return {
                "ok": bool(record),
                "duplicate": record is None,
                "record": record,
                "applied": None,
            }

        if portfolio_manager is None:
            return {
                "ok": False,
                "duplicate": False,
                "record": None,
                "applied": None,
                "error": "缺少持仓管理器，未写入执行记录。",
                "error_code": "missing_portfolio_manager",
            }

        before_portfolio = copy.deepcopy(portfolio_manager.portfolio)
        before_holding = copy.deepcopy(portfolio_manager.get_holding(action.get("code")) or {})
        try:
            applied = portfolio_manager.apply_decision_execution(
                kind=action.get("kind"),
                code=action.get("code"),
                name=action.get("name"),
                amount=amount,
                note=user_note,
                executed_at=timestamp,
                actual_nav=user_nav,
                actual_shares=user_shares,
                transaction_id=txn,
            )
        except Exception as exc:
            rollback_error = _restore_portfolio(portfolio_manager, before_portfolio)
            message = "持仓写回异常，已恢复写回前账本。"
            if rollback_error:
                message = "持仓写回异常，且账本恢复失败：" + rollback_error
            return {
                "ok": False,
                "duplicate": False,
                "record": None,
                "applied": None,
                "before_holding": before_holding,
                "error": message,
                "cause": str(exc)[:160],
                "error_code": "writeback_exception",
            }
        if not isinstance(applied, dict):
            rollback_error = _restore_portfolio(portfolio_manager, before_portfolio)
            message = "持仓写回返回无效结果，已恢复写回前账本。"
            if rollback_error:
                message = "持仓写回返回无效结果，且账本恢复失败：" + rollback_error
            return {
                "ok": False,
                "duplicate": False,
                "record": None,
                "applied": None,
                "before_holding": before_holding,
                "error": message,
                "error_code": "writeback_invalid_result",
            }
        if not applied.get("ok"):
            return {
                "ok": False,
                "duplicate": False,
                "record": None,
                "applied": applied,
                "before_holding": before_holding,
                "error": str(applied.get("error") or "持仓写回失败"),
                "error_code": applied.get("error_code") or "writeback_failed",
            }

        actual_amount = _to_float(applied.get("amount"), amount)
        txn = str(applied.get("transaction_id") or txn)
        try:
            record = history_manager.add_record(
                action,
                user_action=action_key,
                executed_amount=actual_amount,
                user_note=user_note,
                portfolio_total=portfolio_total,
                now=timestamp,
                transaction_id=txn,
                payload_fingerprint=fingerprint,
                actual_nav=facts["nav"],
                actual_shares=facts["shares"],
                writeback=True,
                allow_same_day=True,
            )
            if record is None:
                # Custom history adapters may signal an existing idempotent row
                # with None. Resolve only by transaction ID, never facts alone.
                record = _find_history_by_transaction(history_manager, txn)
                if record is None:
                    raise RuntimeError("处理记录未保存")
        except Exception as exc:
            rollback_error = _restore_portfolio(portfolio_manager, before_portfolio)
            message = "处理记录保存失败，已回滚本地持仓。"
            if rollback_error:
                message = "处理记录保存失败，且持仓回滚失败：" + rollback_error
            return {
                "ok": False,
                "duplicate": False,
                "record": None,
                "applied": applied,
                "before_holding": before_holding,
                "error": message,
                "cause": str(exc)[:160],
                "error_code": "history_save_failed",
            }

        return {
            "ok": True,
            "duplicate": False,
            "idempotent": bool(applied.get("idempotent")),
            "record": record,
            "applied": applied,
            "before_holding": before_holding,
            "after_holding": copy.deepcopy(portfolio_manager.get_holding(action.get("code")) or {}),
        }


def preview_decision_writeback(action, executed_amount, actual_nav=None, actual_shares=None):
    """Pure preview of a would-be writeback using user trade facts."""
    action = action or {}
    kind = str(action.get("kind") or "").strip()
    if kind == "dca":
        return {
            "ok": False,
            "error": "定投请使用确认中心",
            "error_code": "dca_confirmation_required",
        }
    try:
        facts = resolve_amount_nav_shares(executed_amount, actual_nav, actual_shares)
    except LedgerMathError as exc:
        return {"ok": False, "error": exc.message, "error_code": exc.error_code}
    is_sell = kind in {"stop_loss", "take_profit", "drawdown", "sell", "reduce"}
    return {
        "ok": True,
        "kind": kind,
        "direction": "sell" if is_sell else "buy",
        "amount": facts["amount"],
        "nav": facts["nav"],
        "shares": facts["shares"],
        "mode": facts["mode"],
        "headline": (
            ("卖出约 " if is_sell else "买入约 ")
            + f"{facts['amount']:,.2f} 元 · 净值 {facts['nav']:.4f} · 份额 {facts['shares']:.4f}"
        ),
    }


def _find_history_by_transaction(history_manager, transaction_id):
    txn = str(transaction_id or "").strip()
    if not txn or not hasattr(history_manager, "list_records"):
        return None
    for record in history_manager.list_records():
        if str(record.get("transaction_id") or "").strip() == txn:
            return record
    return None


def _has_same_day_record(history_manager, action, user_action, timestamp):
    code = str((action or {}).get("code") or "").strip()
    kind = str((action or {}).get("kind") or "").strip()
    day = str(timestamp)[:10]
    if not code or not kind or not user_action:
        return False
    for record in history_manager.list_records(fund_code=code, user_action=user_action):
        if (
            str(record.get("advisor_kind") or "").strip() == kind
            and str(record.get("created_at") or "")[:10] == day
            # Writeback rows use fingerprint; do not block non-writeback same-day loosely.
            and not record.get("writeback")
        ):
            return True
    return False


def _restore_portfolio(portfolio_manager, snapshot):
    try:
        portfolio_manager.portfolio = copy.deepcopy(snapshot)
        portfolio_manager.save_portfolio()
        return ""
    except Exception as exc:
        return str(exc)[:160]


def _to_float(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(default)
    return number if math.isfinite(number) else float(default)
