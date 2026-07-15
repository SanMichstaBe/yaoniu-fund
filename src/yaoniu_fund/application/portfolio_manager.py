"""
持仓管理应用服务
支持支付宝数据：持有金额 + 持有收益
基于入场净值和最新净值自动计算
"""

import copy
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import wraps

import akshare as ak  # noqa: F401 - legacy monkeypatch compatibility
import pandas as pd

from yaoniu_fund.domain.ledger_math import (
    LedgerMathError,
    payload_fingerprint,
    resolve_amount_nav_shares,
    signed_money,
)
from yaoniu_fund.domain.ledger_math import (
    money as ledger_money,
)
from yaoniu_fund.domain.ledger_math import (
    to_float as ledger_to_float,
)
from yaoniu_fund.infrastructure.providers.fund_market import AkshareFundMarketProvider
from yaoniu_fund.infrastructure.storage.json_store import save_json_file
from yaoniu_fund.infrastructure.storage.portfolio_operations import (
    clear_portfolio_data,
    replace_portfolio_data,  # noqa: F401 - backup/restore compatibility export
)
from yaoniu_fund.infrastructure.storage.portfolio_repository import (
    PortfolioRepository,
    validate_pending_orders,  # noqa: F401 - legacy module export
    validate_portfolio_data,
)
from yaoniu_fund.infrastructure.storage.portfolio_state import (
    portfolio_state_for,
    portfolio_transaction_lock,  # noqa: F401 - backup/restore compatibility export
)


def _portfolio_write_locked(method):
    """Serialize a complete portfolio read-modify-write method."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        refresh = method.__name__ not in {"save_portfolio", "save_pending_orders"}
        with self._portfolio_transaction(refresh=refresh):
            return method(self, *args, **kwargs)
    return wrapped


class PortfolioManager:

    def __init__(
        self,
        config_file='portfolio.json',
        pending_file='pending_orders.json',
        *,
        repository=None,
        market_provider=None,
    ):
        self.repository = repository or PortfolioRepository(
            config_file,
            pending_file,
        )
        self.config_file = self.repository.config_file
        self.pending_file = self.repository.pending_file
        self.market_provider = market_provider or AkshareFundMarketProvider()
        self._portfolio_state = portfolio_state_for(self.config_file)
        self._portfolio_lock = self._portfolio_state.lock
        with self._portfolio_lock:
            self._portfolio_state.portfolio = self.load_portfolio()
            self.pending_orders = self.load_pending_orders()
        self._nav_cache = {}
        self._nav_snapshot_cache = {}

    @contextmanager
    def _portfolio_transaction(self, *, refresh):
        """Hold the full ledger transaction and optionally refresh after locking."""
        with self._portfolio_state.transaction():
            depth = getattr(self, "_write_transaction_depth", 0)
            if depth:
                yield self
                return

            self._write_transaction_depth = 1
            try:
                if refresh:
                    self.portfolio = self.load_portfolio()
                    self.pending_orders = self.load_pending_orders()
                yield self
            finally:
                self._write_transaction_depth = 0

    @property
    def transaction_lock(self):
        """Refresh and lock the full cross-process portfolio transaction."""
        return self._portfolio_transaction(refresh=True)

    @property
    def read_lock(self):
        """Protect an in-process read snapshot without mutating or persisting it."""
        return self._portfolio_lock

    @property
    def portfolio(self):
        return self._portfolio_state.portfolio

    @portfolio.setter
    def portfolio(self, value):
        self._portfolio_state.portfolio = value

    @_portfolio_write_locked
    def reload_from_disk(self):
        """Refresh canonical portfolio and this manager's pending-order view."""
        self.portfolio = self.load_portfolio()
        self.pending_orders = self.load_pending_orders()

    def load_portfolio(self):
        return self.repository.load_portfolio()

    @_portfolio_write_locked
    def save_portfolio(self):
        validated = self.repository.save_portfolio(self.portfolio)
        self.portfolio = validated

    def load_pending_orders(self):
        return self.repository.load_pending_orders()

    @_portfolio_write_locked
    def save_pending_orders(self):
        validated = self.repository.save_pending_orders(self.pending_orders)
        self.pending_orders = validated

    @_portfolio_write_locked
    def add_pending_order(self, code, name, amount, order_date=None, expected_confirm_date=None, note=""):
        self.pending_orders = self.load_pending_orders()
        code = str(code).strip()
        name = str(name).strip() or self.get_fund_name(code)
        try:
            amount = ledger_to_float(ledger_money(amount, message="申购金额必须大于 0"))
        except LedgerMathError:
            return None
        if not code:
            return None
        order_date = self._normalize_date(order_date or datetime.now().date())
        if expected_confirm_date:
            expected_confirm_date = self._normalize_date(expected_confirm_date)
        else:
            expected_confirm_date = (self._parse_date(order_date) + timedelta(days=3)).strftime('%Y-%m-%d')
        order = {
            'id': datetime.now().strftime('%Y%m%d%H%M%S%f') + '-' + code,
            'code': code,
            'name': name,
            'amount': amount,
            'order_date': order_date,
            'expected_confirm_date': expected_confirm_date,
            'status': 'pending',
            'note': str(note or '').strip(),
            'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'transaction_id': '',
            'confirmed_payload': None,
        }
        self.pending_orders.append(order)
        self.save_pending_orders()
        return order

    @_portfolio_write_locked
    def remove_pending_order(self, order_id):
        self.pending_orders = self.load_pending_orders()
        order = next((o for o in self.pending_orders if o.get('id') == order_id), None)
        if not order or str(order.get("status") or "pending") != "pending":
            return False
        order["status"] = "cancelled"
        order["cancelled_at"] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        order["cancel_reason"] = "用户取消"
        self.save_pending_orders()
        return True

    def list_open_pending_orders(self):
        """Return only orders still waiting for confirmation."""
        with self._portfolio_lock:
            self.pending_orders = self.load_pending_orders()
            return [
                copy.deepcopy(order)
                for order in self.pending_orders
                if str(order.get("status") or "pending") == "pending"
            ]

    def list_open_holdings(self):
        """Return active holdings while keeping closed ledger rows auditable."""
        with self._portfolio_lock:
            result = []
            for holding in self.portfolio:
                if not isinstance(holding, dict):
                    continue
                if str(holding.get("status") or "open") == "closed":
                    continue
                if "shares" in holding:
                    try:
                        if float(holding.get("shares") or 0) <= 0:
                            continue
                    except (TypeError, ValueError):
                        continue
                result.append(copy.deepcopy(holding))
            return result

    @_portfolio_write_locked
    def confirm_pending_order(
        self,
        order_id,
        confirmed_amount=None,
        confirmed_profit=0,
        confirmed_nav=None,
        confirmed_shares=None,
        confirmed_date=None,
        now=None,
    ):
        """Confirm a pending purchase using platform NAV/shares facts (no market fetch).

        Returns a result dict. ``ok`` True means the holding ledger reflects the
        confirmed purchase and the pending order is terminal. Exact payload retries
        are idempotent; conflicting payloads are rejected without mutation.
        """
        self.pending_orders = self.load_pending_orders()
        order = next((o for o in self.pending_orders if o.get('id') == order_id), None)
        if not order:
            return {"ok": False, "error": "待确认申购不存在", "error_code": "pending_not_found"}

        now_value = self._execution_datetime(now)
        try:
            order_date = self._parse_date(order.get("order_date"))
            confirmation_date_value = (
                self._parse_date(confirmed_date)
                if confirmed_date is not None
                else now_value.date()
            )
            if confirmation_date_value < order_date:
                return {
                    "ok": False,
                    "error": "实际确认日不能早于申购日",
                    "error_code": "invalid_confirmation_date",
                }
            if confirmation_date_value > now_value.date():
                return {
                    "ok": False,
                    "error": "实际确认日不能晚于今天",
                    "error_code": "invalid_confirmation_date",
                }
            amount_source = confirmed_amount if confirmed_amount is not None else order.get('amount', 0)
            facts = resolve_amount_nav_shares(
                amount_source,
                confirmed_nav,
                confirmed_shares,
            )
            profit = ledger_to_float(
                signed_money(confirmed_profit or 0, error_code="invalid_profit", message="确认收益无效"),
                error_code="invalid_profit",
                message="确认收益无效",
            )
        except (TypeError, ValueError):
            return {"ok": False, "error": "实际确认日无效", "error_code": "invalid_confirmation_date"}
        except LedgerMathError as exc:
            return {"ok": False, "error": exc.message, "error_code": exc.error_code}

        amount = facts["amount"]
        nav = facts["nav"]
        shares_delta = facts["shares"]
        mode = facts["mode"]
        cost_delta = round(amount - profit, 2)
        if cost_delta < 0:
            return {
                "ok": False,
                "error": "确认收益不能大于确认金额",
                "error_code": "invalid_profit",
            }
        confirmation_date = confirmation_date_value.strftime('%Y-%m-%d')
        legacy_fingerprint = payload_fingerprint(
            "pending_confirm", order.get("code"), amount, nav, shares_delta, mode,
        ) + f"|{profit:.2f}"
        fingerprint = legacy_fingerprint + "|" + confirmation_date

        if str(order.get("status") or "") == "confirmed":
            existing_payload = order.get("confirmed_payload") or {}
            existing_fingerprint = existing_payload.get("fingerprint")
            if existing_fingerprint == fingerprint or (
                confirmed_date is None and existing_fingerprint == legacy_fingerprint
            ):
                return {
                    "ok": True,
                    "idempotent": True,
                    "transaction_id": order.get("transaction_id") or "",
                    "code": order.get("code"),
                    "amount": amount,
                    "shares": shares_delta,
                    "nav": nav,
                    "mode": mode,
                    "confirmed_date": existing_payload.get("confirmed_date") or confirmation_date,
                }
            return {
                "ok": False,
                "error": "该待确认申购已确认过，且参数与原确认不一致",
                "error_code": "pending_payload_conflict",
                "conflict": True,
            }

        recovered = self._recover_pending_confirmation(
            order,
            order_id=order_id,
            code=str(order.get('code') or '').strip(),
            fingerprint=fingerprint,
            amount=amount,
            nav=nav,
            shares=shares_delta,
            mode=mode,
            confirmation_date=confirmation_date,
        )
        if recovered is not None:
            return recovered

        before_portfolio = copy.deepcopy(self.portfolio)
        before_pending = copy.deepcopy(self.pending_orders)
        now_text = now_value.strftime('%Y-%m-%d %H:%M:%S')
        code = str(order.get('code') or '').strip()
        name = str(order.get('name') or '').strip() or self.get_fund_name(code)
        transaction_id = self._new_transaction_id("pend_txn_")

        try:
            existing = self.get_holding(code)
            record = {
                'date': confirmation_date,
                'confirmed_at': now_text,
                'kind': 'pending_confirm',
                'amount': amount,
                'nav': nav,
                'shares': shares_delta,
                'profit': profit,
                'cost_delta': cost_delta,
                'note': str(order.get('note') or ''),
                'source': 'pending_order_confirmation',
                'confirmation_mode': mode,
                'transaction_id': transaction_id,
                'pending_order_id': order_id,
                'payload_fingerprint': fingerprint,
            }
            if existing is None:
                self.portfolio.append({
                    'code': code,
                    'name': name,
                    'cost': cost_delta,
                    'shares': shares_delta,
                    'entry_nav': nav,
                    'add_date': confirmation_date,
                    'pending_confirmed_at': now_text,
                    'status': 'open',
                    'execution_records': [record],
                })
            else:
                existing['name'] = name or existing.get('name') or code
                existing['cost'] = round(float(existing.get('cost', 0)) + cost_delta, 2)
                existing['shares'] = round(float(existing.get('shares', 0)) + shares_delta, 4)
                if self._entry_nav_missing(existing.get('entry_nav')):
                    existing['entry_nav'] = nav
                existing['pending_confirmed_at'] = now_text
                if existing.get('status') == 'closed':
                    existing['status'] = 'open'
                    existing.pop('closed_at', None)
                existing.setdefault('execution_records', []).append(record)

            self._mark_pending_order_confirmed(order, record, fingerprint)
            # Keep terminal row for idempotent retries; UI lists open only.
            self.save_portfolio()
            self.save_pending_orders()
        except Exception as exc:
            self.portfolio = before_portfolio
            self.pending_orders = before_pending
            rollback_errors = []
            try:
                self.save_portfolio()
            except Exception as rollback_exc:
                rollback_errors.append("持仓账本：" + str(rollback_exc)[:120])
            try:
                self.save_pending_orders()
            except Exception as rollback_exc:
                rollback_errors.append("待确认账本：" + str(rollback_exc)[:120])
            if rollback_errors:
                return {
                    "ok": False,
                    "error": "待确认写账失败且自动回滚不完整，账本状态需要人工核对：" + "；".join(rollback_errors),
                    "error_code": "pending_rollback_failed",
                    "state_uncertain": True,
                }
            return {
                "ok": False,
                "error": "待确认写账失败，已恢复：" + str(exc)[:160],
                "error_code": "pending_persist_failed",
            }

        return {
            "ok": True,
            "idempotent": False,
            "transaction_id": transaction_id,
            "code": code,
            "amount": amount,
            "shares": shares_delta,
            "nav": nav,
            "mode": mode,
            "cost": cost_delta,
            "confirmed_date": confirmation_date,
        }

    def _recover_pending_confirmation(
        self,
        order,
        *,
        order_id,
        code,
        fingerprint,
        amount,
        nav,
        shares,
        mode,
        confirmation_date,
    ):
        """Repair a pending row when its portfolio write already reached disk."""
        matches = []
        for holding in self.portfolio:
            if not isinstance(holding, dict):
                continue
            for record in holding.get("execution_records") or []:
                if not isinstance(record, dict):
                    continue
                if str(record.get("pending_order_id") or "") == str(order_id):
                    matches.append((holding, record))

        if not matches:
            return None
        if len(matches) != 1:
            return {
                "ok": False,
                "error": "同一待确认申购存在多条持仓流水，已停止自动恢复",
                "error_code": "pending_ledger_conflict",
                "conflict": True,
            }

        holding, record = matches[0]
        transaction_id = str(record.get("transaction_id") or "").strip()
        stored_fingerprint = str(record.get("payload_fingerprint") or "").strip()
        if (
            str(holding.get("code") or "").strip() != code
            or record.get("kind") != "pending_confirm"
            or record.get("source") != "pending_order_confirmation"
            or not transaction_id
            or not stored_fingerprint
        ):
            return {
                "ok": False,
                "error": "待确认申购与已落持仓流水不一致，已停止自动恢复",
                "error_code": "pending_ledger_conflict",
                "conflict": True,
            }
        try:
            stored_mode = str(record.get("confirmation_mode") or "")
            if stored_mode == "nav":
                stored_facts = resolve_amount_nav_shares(
                    record.get("amount"), record.get("nav"), None,
                )
            elif stored_mode == "shares":
                stored_facts = resolve_amount_nav_shares(
                    record.get("amount"), None, record.get("shares"),
                )
            elif stored_mode == "nav_and_shares":
                stored_facts = resolve_amount_nav_shares(
                    record.get("amount"), record.get("nav"), record.get("shares"),
                )
            else:
                raise LedgerMathError("invalid_confirmation", "确认方式无效")
            stored_profit = ledger_to_float(
                signed_money(
                    record.get("profit", 0),
                    error_code="invalid_profit",
                    message="确认收益无效",
                ),
                error_code="invalid_profit",
                message="确认收益无效",
            )
            stored_date = self._parse_date(record.get("date")).strftime('%Y-%m-%d')
            reconstructed_fingerprint = payload_fingerprint(
                "pending_confirm",
                code,
                stored_facts["amount"],
                stored_facts["nav"],
                stored_facts["shares"],
                stored_mode,
            ) + f"|{stored_profit:.2f}|{stored_date}"
        except (LedgerMathError, TypeError, ValueError):
            return {
                "ok": False,
                "error": "待确认申购已落持仓流水的成交数据无效，已停止自动恢复",
                "error_code": "pending_ledger_conflict",
                "conflict": True,
            }
        if reconstructed_fingerprint != stored_fingerprint:
            return {
                "ok": False,
                "error": "待确认申购已落持仓流水的成交参数不一致，已停止自动恢复",
                "error_code": "pending_ledger_conflict",
                "conflict": True,
            }
        if stored_fingerprint != fingerprint:
            return {
                "ok": False,
                "error": "该待确认申购已有不同成交参数的持仓流水",
                "error_code": "pending_payload_conflict",
                "conflict": True,
            }

        before_pending = copy.deepcopy(self.pending_orders)
        try:
            self._mark_pending_order_confirmed(order, record, stored_fingerprint)
            self.save_pending_orders()
        except Exception as exc:
            self.pending_orders = before_pending
            try:
                self.save_pending_orders()
            except Exception as rollback_exc:
                return {
                    "ok": False,
                    "error": (
                        "待确认申购恢复失败且终态账本回滚不完整："
                        + str(rollback_exc)[:160]
                    ),
                    "error_code": "pending_rollback_failed",
                    "state_uncertain": True,
                }
            return {
                "ok": False,
                "error": "待确认申购恢复失败，已保留原待确认状态：" + str(exc)[:160],
                "error_code": "pending_persist_failed",
            }

        return {
            "ok": True,
            "idempotent": True,
            "transaction_id": transaction_id,
            "code": code,
            "amount": amount,
            "shares": shares,
            "nav": nav,
            "mode": mode,
            "cost": record.get("cost_delta"),
            "confirmed_date": confirmation_date,
        }

    @staticmethod
    def _mark_pending_order_confirmed(order, record, fingerprint):
        order['status'] = 'confirmed'
        order['confirmed_at'] = str(record.get('confirmed_at') or '')
        order['actual_confirm_date'] = str(record.get('date') or '')
        order['transaction_id'] = str(record.get('transaction_id') or '')
        order['confirmed_payload'] = {
            'amount': record.get('amount'),
            'nav': record.get('nav'),
            'shares': record.get('shares'),
            'profit': record.get('profit', 0),
            'mode': record.get('confirmation_mode'),
            'confirmed_date': str(record.get('date') or ''),
            'fingerprint': str(fingerprint or ''),
        }

    @_portfolio_write_locked
    def clear_all_holdings(self):
        """清空全部持仓。先把旧文件备份成 portfolio.backup.json 再清空，
        避免误删不可逆。返回备份数据条数。"""
        count = clear_portfolio_data(self.config_file, save_func=save_json_file)
        self._nav_cache = {}
        self._nav_snapshot_cache = {}
        return count

    def clear_nav_cache(self):
        """Invalidate both NAV views before an explicit refresh."""
        self._nav_cache.clear()
        self._nav_snapshot_cache.clear()

    def _nav_day_key(self, code):
        """Day-scoped cache key so overnight Streamlit processes re-fetch T+1 NAV."""
        return str(code or "").strip() + "_" + datetime.now().strftime("%Y-%m-%d")

    def get_current_nav(self, code):
        code = str(code).strip()
        day_key = self._nav_day_key(code)
        if day_key in self._nav_cache:
            return self._nav_cache[day_key]
        snapshot = self.get_nav_snapshot(code)
        if snapshot.get('current_nav', 0) > 0:
            return snapshot['current_nav']
        import time
        for attempt in range(3):
            try:
                if attempt > 0:
                    time.sleep(2)
                df = self.market_provider.fetch_nav_history(code)
                if df is not None and not df.empty:
                    nav_column = '单位净值' if '单位净值' in df.columns else '累计净值'
                    nav = float(df.iloc[-1][nav_column])
                    self._nav_cache[day_key] = nav
                    return nav
            except Exception as e:
                if attempt == 2:
                    print(f"获取基金{code}净值失败: {e}")
        return 0

    def get_nav_snapshot(self, code):
        """返回最新净值和前一交易日净值，用于估算最近一个净值日收益。"""
        code = str(code).strip()
        day_key = self._nav_day_key(code)
        if day_key in self._nav_snapshot_cache:
            return self._nav_snapshot_cache[day_key]

        snapshot = {
            'current_nav': 0,
            'previous_nav': 0,
            'nav_date': '',
            'previous_nav_date': '',
            'daily_nav_change_pct': 0,
            'has_daily_change': False,
        }
        import time
        for attempt in range(3):
            try:
                if attempt > 0:
                    time.sleep(2)
                df = self.market_provider.fetch_nav_history(code)
                if df is not None and not df.empty:
                    nav_column = '单位净值' if '单位净值' in df.columns else '累计净值'
                    current_row = df.iloc[-1]
                    current_nav = float(current_row[nav_column])
                    previous_nav = 0
                    previous_date = ''
                    if len(df) >= 2:
                        previous_row = df.iloc[-2]
                        previous_nav = float(previous_row[nav_column])
                        previous_date = self._extract_nav_date(previous_row)

                    snapshot.update({
                        'current_nav': current_nav,
                        'previous_nav': previous_nav,
                        'nav_date': self._extract_nav_date(current_row),
                        'previous_nav_date': previous_date,
                        'daily_nav_change_pct': (
                            round((current_nav - previous_nav) / previous_nav * 100, 2)
                            if previous_nav > 0 else 0
                        ),
                        'has_daily_change': previous_nav > 0,
                    })
                    self._nav_cache[day_key] = current_nav
                    break
            except Exception as e:
                if attempt == 2:
                    print(f"获取基金{code}净值快照失败: {e}")

        self._nav_snapshot_cache[day_key] = snapshot
        return snapshot

    def get_fund_name(self, code):
        if not hasattr(self, '_fund_names_cache'):
            try:
                self._fund_names_cache = self.market_provider.fetch_fund_names()
            except Exception:
                self._fund_names_cache = None

        if self._fund_names_cache is not None and not self._fund_names_cache.empty:
            row = self._fund_names_cache[self._fund_names_cache['基金代码'] == code]
            if not row.empty:
                return str(row.iloc[0]['基金简称'])
        return "基金" + code

    @_portfolio_write_locked
    def add_holding(self, code, name, amount, profit):
        """添加持仓快照。
        amount: 持有金额(市值)
        profit: 持有收益(正负数)

        Snapshot entry (not a trade confirmation): shares are derived from the
        current market NAV only to reconstruct a point-in-time book. Trade
        write-backs must use apply_decision_execution / pending confirmation
        with user-provided NAV or shares.
        """
        code = str(code or "").strip()
        for h in self.portfolio:
            if h['code'] == code:
                return False

        try:
            amount = ledger_to_float(ledger_money(amount, message="持有金额必须大于 0"))
            profit = ledger_to_float(
                signed_money(profit or 0, error_code="invalid_profit", message="持有收益无效"),
                error_code="invalid_profit",
                message="持有收益无效",
            )
        except LedgerMathError:
            return False
        cost = round(amount - profit, 2)
        if cost < 0:
            return False
        nav = self.get_current_nav(code)
        if nav <= 0:
            return False
        try:
            facts = resolve_amount_nav_shares(amount, nav, None)
            shares = facts["shares"]
            entry_nav = facts["nav"]
        except LedgerMathError:
            return False

        self.portfolio.append({
            'code': code,
            'name': name,
            'cost': cost,
            'shares': shares,
            'entry_nav': entry_nav,
            'add_date': datetime.now().strftime('%Y-%m-%d'),
            'status': 'open',
        })
        self.save_portfolio()
        return True

    @_portfolio_write_locked
    def import_holding_snapshots(self, rows, mode='upsert'):
        """Import current holding snapshots from a user-provided table.

        rows should contain code/name/amount/profit. The import recalibrates
        cost and shares from the latest NAV while preserving existing DCA data
        and historical entry_nav when already present.
        """
        summary = {'added': 0, 'updated': 0, 'skipped': []}
        changed = False
        mode = mode if mode in ['upsert', 'add_only', 'update_only'] else 'upsert'

        for row in rows or []:
            code = str(row.get('code', '')).strip()
            if not code:
                summary['skipped'].append({'code': '', 'reason': '缺少基金代码'})
                continue

            try:
                amount = ledger_to_float(
                    ledger_money(row.get('amount') or 0, message="持有金额必须大于 0")
                )
                profit = ledger_to_float(
                    signed_money(row.get('profit') or 0, message="持有收益无效"),
                    message="持有收益无效",
                )
            except (TypeError, ValueError, LedgerMathError):
                summary['skipped'].append({'code': code, 'reason': '金额或收益无法识别'})
                continue

            nav = self.get_current_nav(code)
            if nav <= 0:
                summary['skipped'].append({'code': code, 'reason': '无法获取最新净值，未写入'})
                continue

            existing = self.get_holding(code)
            if existing and mode == 'add_only':
                summary['skipped'].append({'code': code, 'reason': '已存在，按仅新增模式跳过'})
                continue
            if not existing and mode == 'update_only':
                summary['skipped'].append({'code': code, 'reason': '不存在，按仅校准模式跳过'})
                continue

            name = str(row.get('name') or '').strip()
            if not name:
                name = existing.get('name') if existing else self.get_fund_name(code)
            cost = round(amount - profit, 2)
            if cost < 0:
                summary['skipped'].append({'code': code, 'reason': '收益不能大于持有金额'})
                continue
            try:
                facts = resolve_amount_nav_shares(amount, nav, None)
                shares = facts["shares"]
                nav_value = facts["nav"]
            except LedgerMathError as exc:
                summary['skipped'].append({'code': code, 'reason': exc.message})
                continue
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            if existing:
                before_calibration = {
                    'cost': existing.get('cost'),
                    'shares': existing.get('shares'),
                    'entry_nav': existing.get('entry_nav'),
                }
                existing['name'] = name
                existing['cost'] = cost
                existing['shares'] = shares
                # Preserve historical entry price; only fill when missing.
                if self._entry_nav_missing(existing.get('entry_nav')):
                    existing['entry_nav'] = nav_value
                existing['import_updated_at'] = now
                existing['import_source'] = str(row.get('source') or 'holding_import')
                existing.setdefault('execution_records', []).append({
                    'date': now[:10],
                    'recorded_at': now,
                    'kind': 'import_calibration',
                    'source': existing['import_source'],
                    'transaction_id': self._new_transaction_id("cal_txn_"),
                    'before': before_calibration,
                    'after': {
                        'cost': cost,
                        'shares': shares,
                        'entry_nav': existing.get('entry_nav'),
                    },
                    'note': '用户导入持仓快照校准',
                })
                if existing.get('status') == 'closed' and shares > 0:
                    existing['status'] = 'open'
                    existing.pop('closed_at', None)
                summary['updated'] += 1
            else:
                self.portfolio.append({
                    'code': code,
                    'name': name,
                    'cost': cost,
                    'shares': shares,
                    'entry_nav': nav_value,
                    'add_date': datetime.now().strftime('%Y-%m-%d'),
                    'import_updated_at': now,
                    'import_source': str(row.get('source') or 'holding_import'),
                    'status': 'open',
                })
                summary['added'] += 1
            changed = True

        if changed:
            self.save_portfolio()
        return summary

    @_portfolio_write_locked
    def add_or_update_dca_plan(self, code, name, amount, start_date, enabled=True, frequency='daily', day_of_week=1, day_of_month=1):
        """Create or update a schedule while preserving already-due event snapshots.

        The boolean return value remains backward compatible: ``True`` means a
        new holding was created, while ``False`` means either an existing holding
        was updated or validation/persistence failed.  Callers that need the
        detailed error contract should use ``dca_confirmation_service`` directly.
        """
        from yaoniu_fund.application.dca_confirmation_service import save_dca_plan

        result = save_dca_plan(
            self,
            code,
            name,
            amount,
            start_date,
            enabled,
            frequency,
            day_of_week,
            day_of_month,
        )
        return bool(result.get('ok') and result.get('created_holding'))

    def add_or_update_daily_dca_plan(self, code, name, daily_amount, start_date, enabled=True):
        return self.add_or_update_dca_plan(code, name, daily_amount, start_date, enabled, 'daily')

    def preview_due_dca(self, today=None):
        """只读预览截至指定日期已到期、但尚未确认执行的定投计划。

        该方法只计算计划日期，不获取净值、不修改内存中的持仓，也不写盘。
        返回值按基金计划聚合；每项包含 ``due_dates`` 和 ``due_count``，供 UI
        展示后由用户逐笔确认。计划日期不是成交日期，不能直接用于持仓记账。
        """
        from yaoniu_fund.application.dca_confirmation_service import aggregate_due_events, preview_dca_events

        events = preview_dca_events(self, today=today)
        if not isinstance(events, list):
            return []
        rows = aggregate_due_events(events)
        if not isinstance(rows, list):
            return []
        # Preserve the legacy read-only preview schema for existing integrations.
        return [{
            'code': row.get('code', ''),
            'name': row.get('name', ''),
            'amount': row.get('amount', 0),
            'frequency': row.get('frequency', 'daily'),
            'start_date': row.get('start_date', ''),
            'last_record_date': row.get('last_record_date', ''),
            'due_dates': list(row.get('due_dates') or []),
            'due_count': int(row.get('due_count') or 0),
        } for row in rows]

    def apply_dca(self, today=None):
        """兼容旧调用，但禁止自动补记或修改持仓。

        定投计划只表示提醒，不代表真实成交。调用方应先使用
        :meth:`preview_due_dca` 展示到期计划，并在定投确认中心按具体
        ``event_id`` 确认真实成交。AI 决策写回不再支持定投记账。
        """
        return 0

    def apply_daily_dca(self, today=None):
        return self.apply_dca(today)

    @_portfolio_write_locked
    def remove_dca_plan(self, code):
        from yaoniu_fund.application.dca_confirmation_service import delete_dca_plan

        return bool(delete_dca_plan(self, code).get('ok'))

    @_portfolio_write_locked
    def toggle_dca_plan(self, code, enabled):
        from yaoniu_fund.application.dca_confirmation_service import set_dca_plan_enabled

        return bool(set_dca_plan_enabled(self, code, enabled).get('ok'))

    def get_holding(self, code):
        for h in self.portfolio:
            if h['code'] == code:
                return h
        return None

    @_portfolio_write_locked
    def remove_holding(self, code):
        for h in self.portfolio:
            if h['code'] == code:
                if str(h.get('status') or 'open') == 'closed':
                    return False
                h['status'] = 'closed'
                h['closed_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                h['close_reason'] = '用户移出当前持仓'
                self.save_portfolio()
                return True
        return False

    @_portfolio_write_locked
    def remove_holdings(self, codes):
        code_set = {str(code).strip() for code in codes if str(code).strip()}
        if not code_set:
            return 0

        removed = 0
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        for holding in self.portfolio:
            if (
                str(holding.get('code', '')).strip() in code_set
                and str(holding.get('status') or 'open') != 'closed'
            ):
                holding['status'] = 'closed'
                holding['closed_at'] = now
                holding['close_reason'] = '用户批量移出当前持仓'
                removed += 1
        if removed:
            self.save_portfolio()
        return removed

    @_portfolio_write_locked
    def apply_decision_execution(
        self,
        kind,
        code,
        name="",
        amount=0.0,
        note="",
        executed_at=None,
        actual_nav=None,
        actual_shares=None,
        transaction_id=None,
    ):
        """Apply a user-confirmed AI decision using platform trade facts.

        Requires actual NAV and/or confirmed shares. Never fetches market NAV
        to invent a trade. DCA is rejected (use confirmation center).
        """
        code = str(code or "").strip()
        kind = str(kind or "").strip()
        if kind == "dca":
            return {
                "ok": False,
                "error": "定投不能从 AI 决策单直接写回，请在定投确认中心按计划日核对成交。",
                "error_code": "dca_confirmation_required",
            }
        name = str(name or "").strip() or self.get_fund_name(code)
        if not code:
            return {"ok": False, "error": "基金代码无效", "error_code": "invalid_code"}

        try:
            facts = resolve_amount_nav_shares(amount, actual_nav, actual_shares)
        except LedgerMathError as exc:
            return {"ok": False, "error": exc.message, "error_code": exc.error_code}

        amount = facts["amount"]
        nav = facts["nav"]
        shares_delta = facts["shares"]
        mode = facts["mode"]
        fingerprint = payload_fingerprint(kind, code, amount, nav, shares_delta, mode)
        txn = str(transaction_id or "").strip() or self._new_transaction_id("exec_txn_")

        idempotent = self._find_execution_idempotent(code, txn, fingerprint)
        if idempotent is not None:
            return idempotent

        buy_kinds = {"buy_new", "add", "trial_buy", "watch_buy"}
        sell_kinds = {"stop_loss", "take_profit", "drawdown", "sell", "reduce"}

        if kind in buy_kinds:
            return self._apply_buy_execution(
                code,
                name,
                amount,
                nav,
                shares_delta,
                mode,
                kind=kind,
                note=note,
                executed_at=executed_at,
                transaction_id=txn,
                fingerprint=fingerprint,
            )
        if kind in sell_kinds:
            return self._apply_sell_execution(
                code,
                amount,
                nav,
                shares_delta,
                mode,
                kind=kind,
                note=note,
                executed_at=executed_at,
                transaction_id=txn,
                fingerprint=fingerprint,
            )
        return {"ok": False, "error": "该动作类型不支持写回持仓：" + kind, "error_code": "unsupported_kind"}

    def _find_execution_idempotent(self, code, transaction_id, fingerprint):
        # Transaction ID is the idempotency authority. The same economic facts
        # may legitimately occur again in a later, distinct transaction.
        for holding in self.portfolio:
            if not isinstance(holding, dict):
                continue
            for record in holding.get("execution_records") or []:
                if not isinstance(record, dict):
                    continue
                if str(record.get("transaction_id") or "") != transaction_id:
                    continue
                if str(record.get("payload_fingerprint") or "") == fingerprint:
                    return self._idempotent_result(holding, record, transaction_id)
                return {
                    "ok": False,
                    "error": "相同交易编号已存在但成交参数不一致",
                    "error_code": "execution_payload_conflict",
                    "conflict": True,
                    "transaction_id": transaction_id,
                }
        return None

    def _idempotent_result(self, holding, record, transaction_id):
        mode = "created"
        if str(record.get("kind") or "") in {
            "stop_loss", "take_profit", "drawdown", "sell", "reduce",
        }:
            mode = "removed" if holding.get("status") == "closed" else "reduced"
        elif float(holding.get("shares") or 0) > float(record.get("shares") or 0):
            mode = "increased"
        return {
            "ok": True,
            "idempotent": True,
            "mode": mode,
            "code": holding.get("code"),
            "amount": record.get("amount"),
            "shares": holding.get("shares"),
            "cost": holding.get("cost"),
            "nav": record.get("nav"),
            "transaction_id": transaction_id,
            "confirmation_mode": record.get("confirmation_mode"),
        }

    def _apply_buy_execution(
        self,
        code,
        name,
        amount,
        nav,
        shares_delta,
        mode,
        kind="add",
        note="",
        executed_at=None,
        transaction_id="",
        fingerprint="",
    ):
        if kind == "dca":
            return {
                "ok": False,
                "error": "定投不能绕过确认中心写回。",
                "error_code": "dca_confirmation_required",
            }
        holding = self.get_holding(code)
        now_value = self._execution_datetime(executed_at)
        now = now_value.strftime('%Y-%m-%d %H:%M:%S')
        confirmation_date = now_value.strftime('%Y-%m-%d')
        record = {
            'date': now,
            'kind': kind,
            'amount': amount,
            'nav': nav,
            'shares': shares_delta,
            'note': str(note or ''),
            'source': 'ai_decision_execution',
            'confirmation_mode': mode,
            'transaction_id': transaction_id,
            'payload_fingerprint': fingerprint,
        }
        if holding is None or holding.get('status') == 'closed':
            if holding is not None and holding.get('status') == 'closed':
                holding['name'] = name or holding.get('name') or code
                holding['cost'] = amount
                holding['shares'] = shares_delta
                holding['entry_nav'] = nav
                holding['add_date'] = confirmation_date
                holding['status'] = 'open'
                holding.pop('closed_at', None)
                holding.setdefault('execution_records', []).append(record)
                self.save_portfolio()
                return {
                    "ok": True,
                    "idempotent": False,
                    "mode": "created",
                    "code": code,
                    "amount": amount,
                    "shares": shares_delta,
                    "cost": amount,
                    "nav": nav,
                    "transaction_id": transaction_id,
                    "confirmation_mode": mode,
                }
            new_holding = {
                'code': code,
                'name': name,
                'cost': amount,
                'shares': shares_delta,
                'entry_nav': nav,
                'add_date': confirmation_date,
                'status': 'open',
                'execution_records': [record],
            }
            self.portfolio.append(new_holding)
            self.save_portfolio()
            return {
                "ok": True,
                "idempotent": False,
                "mode": "created",
                "code": code,
                "amount": amount,
                "shares": shares_delta,
                "cost": amount,
                "nav": nav,
                "transaction_id": transaction_id,
                "confirmation_mode": mode,
            }

        holding['name'] = name or holding.get('name') or code
        holding['cost'] = round(float(holding.get('cost', 0)) + amount, 2)
        holding['shares'] = round(float(holding.get('shares', 0)) + shares_delta, 4)
        if self._entry_nav_missing(holding.get('entry_nav')):
            holding['entry_nav'] = nav
        holding.setdefault('execution_records', []).append(record)
        self.save_portfolio()
        return {
            "ok": True,
            "idempotent": False,
            "mode": "increased",
            "code": code,
            "amount": amount,
            "shares": round(float(holding.get('shares', 0)), 4),
            "cost": round(float(holding.get('cost', 0)), 2),
            "nav": nav,
            "transaction_id": transaction_id,
            "confirmation_mode": mode,
        }

    @staticmethod
    def _execution_datetime(value=None):
        if isinstance(value, datetime):
            return value
        if value:
            try:
                return datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
            except ValueError:
                pass
        return datetime.now()

    def _apply_sell_execution(
        self,
        code,
        amount,
        nav,
        shares_delta,
        mode,
        kind="sell",
        note="",
        executed_at=None,
        transaction_id="",
        fingerprint="",
    ):
        holding = self.get_holding(code)
        if not holding or holding.get('status') == 'closed':
            return {"ok": False, "error": "持仓中不存在该基金", "error_code": "holding_missing"}

        shares = float(holding.get('shares', 0) or 0)
        cost = float(holding.get('cost', 0) or 0)
        if shares <= 0:
            return {"ok": False, "error": "当前份额无效，未写回", "error_code": "invalid_holding_shares"}

        # Cap sold shares to current holding; amount/nav are platform facts for the sale.
        sold_shares = min(shares_delta, shares)
        if sold_shares <= 0:
            return {"ok": False, "error": "卖出份额无效", "error_code": "invalid_shares"}

        # Recompute money for the capped portion while preserving user NAV.
        sell_amount = round(sold_shares * nav, 2) if abs(sold_shares - shares_delta) > 1e-9 else amount
        if abs(sold_shares - shares_delta) <= 1e-9:
            sell_amount = amount
        else:
            try:
                sell_amount = resolve_amount_nav_shares(None, nav, sold_shares, require_amount=False)["amount"]
            except LedgerMathError:
                sell_amount = round(sold_shares * nav, 2)

        ratio = sold_shares / shares
        cost_delta = round(cost * ratio, 2)
        now = self._execution_datetime(executed_at).strftime('%Y-%m-%d %H:%M:%S')
        record = {
            'date': now,
            'kind': kind,
            'amount': sell_amount,
            'nav': nav,
            'shares': round(-sold_shares, 4),
            'note': str(note or ''),
            'source': 'ai_decision_execution',
            'confirmation_mode': mode,
            'transaction_id': transaction_id,
            'payload_fingerprint': fingerprint,
        }

        # Full close: keep the holding row so execution history remains auditable.
        if ratio >= 0.999 or sold_shares >= shares - 1e-9:
            holding['shares'] = 0.0
            holding['cost'] = 0.0
            holding['status'] = 'closed'
            holding['closed_at'] = now
            holding.setdefault('execution_records', []).append(record)
            self.save_portfolio()
            return {
                "ok": True,
                "idempotent": False,
                "mode": "removed",
                "code": code,
                "amount": sell_amount,
                "shares": 0.0,
                "cost": 0.0,
                "nav": nav,
                "transaction_id": transaction_id,
                "confirmation_mode": mode,
            }

        holding['shares'] = round(max(0.0, shares - sold_shares), 4)
        holding['cost'] = round(max(0.0, cost - cost_delta), 2)
        holding.setdefault('execution_records', []).append(record)
        self.save_portfolio()
        return {
            "ok": True,
            "idempotent": False,
            "mode": "reduced",
            "code": code,
            "amount": sell_amount,
            "shares": round(float(holding.get('shares', 0)), 4),
            "cost": round(float(holding.get('cost', 0)), 2),
            "nav": nav,
            "transaction_id": transaction_id,
            "confirmation_mode": mode,
        }

    def _new_transaction_id(self, prefix="exec_txn_"):
        existing = set()
        for holding in self.portfolio:
            for key in ("dca_events", "dca_records", "execution_records"):
                for record in holding.get(key) or []:
                    if isinstance(record, dict) and record.get("transaction_id"):
                        existing.add(str(record.get("transaction_id")))
        for order in self.pending_orders or []:
            if isinstance(order, dict) and order.get("transaction_id"):
                existing.add(str(order.get("transaction_id")))
        while True:
            candidate = str(prefix) + uuid.uuid4().hex
            if candidate not in existing:
                return candidate

    @staticmethod
    def _entry_nav_missing(value):
        if value is None:
            return True
        if isinstance(value, str) and not value.strip():
            return True
        try:
            return float(value) <= 0
        except (TypeError, ValueError):
            return True

    def calculate_portfolio_value(self):
        """基于最新净值计算所有持仓（只读，不因兼容旧格式而写盘）。"""
        with self._portfolio_lock:
            portfolio_snapshot = validate_portfolio_data(self.portfolio, self.config_file)

        total_amount = 0
        total_profit = 0
        total_daily_profit = 0
        total_previous_amount = 0
        has_daily_change = False
        holdings_detail = []

        for h in portfolio_snapshot:
            if h.get('status') == 'closed' or float(h.get('shares') or 0) <= 0 and 'shares' in h:
                # Closed or zero-share rows stay on disk for audit but skip market value.
                if h.get('status') == 'closed' or float(h.get('shares') or 0) <= 0:
                    continue

            nav_snapshot = self.get_nav_snapshot(h['code'])
            current_nav = nav_snapshot.get('current_nav', 0)
            previous_nav = nav_snapshot.get('previous_nav', 0)
            cost = h['cost']

            # Legacy rows without shares: estimate in memory only, never save.
            if 'shares' not in h:
                old_amount = h.get('amount', cost + h.get('profit', 0))
                shares = (old_amount / current_nav) if current_nav > 0 else 0
            else:
                shares = h['shares']

            amount = shares * current_nav
            profit = amount - cost
            profit_pct = (profit / cost * 100) if cost > 0 else 0
            previous_amount = shares * previous_nav if previous_nav > 0 else 0
            daily_profit = amount - previous_amount if previous_amount > 0 else 0
            daily_profit_pct = (daily_profit / previous_amount * 100) if previous_amount > 0 else 0

            total_amount += amount
            total_profit += profit
            if previous_amount > 0:
                total_daily_profit += daily_profit
                total_previous_amount += previous_amount
                has_daily_change = True

            holdings_detail.append({
                'code': h['code'],
                'name': h['name'],
                'amount': round(amount, 2),
                'cost': round(cost, 2),
                'current_nav': current_nav,
                'previous_nav': previous_nav,
                'nav_date': nav_snapshot.get('nav_date', ''),
                'previous_nav_date': nav_snapshot.get('previous_nav_date', ''),
                'profit': round(profit, 2),
                'profit_pct': round(profit_pct, 2),
                'daily_profit': round(daily_profit, 2),
                'daily_profit_pct': round(daily_profit_pct, 2),
                'has_daily_change': previous_amount > 0,
            })

        total_cost = total_amount - total_profit
        total_profit_pct = (total_profit / total_cost * 100) if total_cost > 0 else 0
        total_daily_profit_pct = (
            total_daily_profit / total_previous_amount * 100
            if total_previous_amount > 0 else 0
        )

        return {
            'holdings': holdings_detail,
            'total_cost': round(total_cost, 2),
            'total_value': round(total_amount, 2),
            'total_profit': round(total_profit, 2),
            'total_profit_pct': round(total_profit_pct, 2),
            'daily_profit': round(total_daily_profit, 2),
            'daily_profit_pct': round(total_daily_profit_pct, 2),
            'has_daily_change': has_daily_change,
        }

    def get_portfolio_allocation(self):
        allocation = {}
        total = 0
        with self._portfolio_lock:
            portfolio_snapshot = validate_portfolio_data(self.portfolio, self.config_file)
        for h in portfolio_snapshot:
            if str(h.get('status') or 'open') == 'closed':
                continue
            if 'shares' in h and float(h.get('shares') or 0) <= 0:
                continue
            nav = self.get_current_nav(h['code'])
            if 'shares' in h:
                amount = h['shares'] * nav
            else:
                amount = h.get('amount', h['cost'])
            total += amount
            name = h['name']
            if '债' in name:
                cat = '债券'
            elif '纳' in name or 'QDII' in name or '全球' in name or '美国' in name or '海外' in name:
                cat = '海外'
            elif '科技' in name or 'AI' in name or '半导体' in name or '芯片' in name or 'CPO' in name:
                cat = '科技'
            elif '消费' in name or '白酒' in name:
                cat = '消费'
            elif '医药' in name or '医疗' in name:
                cat = '医药'
            elif '新能源' in name:
                cat = '新能源'
            elif '沪深' in name or '中证' in name or '上证' in name or '宽基' in name:
                cat = '指数'
            else:
                cat = '其他'
            if cat not in allocation:
                allocation[cat] = 0
            allocation[cat] += amount
        for cat in allocation:
            allocation[cat] = round(allocation[cat] / total * 100, 1) if total > 0 else 0
        return allocation

    def _normalize_date(self, value):
        return self._parse_date(value).strftime('%Y-%m-%d')

    def _parse_date(self, value):
        if hasattr(value, 'strftime') and not isinstance(value, str):
            return value.date() if hasattr(value, 'date') else value
        text = str(value).strip()
        if not text or text.lower() == 'none':
            raise ValueError("date value is empty or None")
        return datetime.strptime(text, '%Y-%m-%d').date()

    @staticmethod
    def _extract_nav_date(row):
        for key in ['净值日期', '日期', 'date']:
            if key in row and pd.notna(row[key]):
                return str(row[key])[:10]
        return ''
