"""应用服务层的定投幂等与事务回滚集成测试。"""

import copy

import pytest

from yaoniu_fund.application.dca_confirmation_service import (
    confirm_dca_event,
    list_dca_events,
    prepare_dca_confirmation_center,
    save_dca_plan,
)
from yaoniu_fund.application.decision_execution_service import persist_decision_handling
from yaoniu_fund.application.portfolio_manager import PortfolioManager
from yaoniu_fund.infrastructure.storage.json_store import load_json_file


def build_manager(tmp_path):
    """使用独立临时账本创建持仓管理器。"""
    return PortfolioManager(
        config_file=str(tmp_path / "portfolio.json"),
        pending_file=str(tmp_path / "pending.json"),
    )


def prepare_one_daily_event(manager, code="000001"):
    """创建并物化一个固定计划日事项。"""
    saved = save_dca_plan(
        manager,
        code,
        "测试基金",
        100,
        "2026-07-01",
        today="2026-06-30",
        now="2026-06-30T09:00:00+08:00",
    )
    prepared = prepare_dca_confirmation_center(
        manager,
        today="2026-07-01",
        now="2026-07-01T08:00:00+08:00",
    )
    events = list_dca_events(manager, status="pending")

    assert saved["ok"] is True
    assert prepared["created_events"] == 1
    assert len(events) == 1
    return events[0]["event_id"]


def interrupt_pending_confirmation_after_portfolio_write(tmp_path):
    """制造持仓已落盘、待确认终态尚未落盘的中断快照。"""
    manager = build_manager(tmp_path)
    order = manager.add_pending_order(
        "000099",
        "中断恢复基金",
        100,
        order_date="2026-07-01",
        expected_confirm_date="2026-07-01",
    )

    def interrupt_pending_save():
        raise KeyboardInterrupt("simulated process interruption")

    manager.save_pending_orders = interrupt_pending_save
    with pytest.raises(KeyboardInterrupt, match="simulated process interruption"):
        manager.confirm_pending_order(
            order["id"],
            confirmed_amount=100,
            confirmed_profit=0,
            confirmed_nav=2,
            confirmed_date="2026-07-01",
            now="2026-07-01T15:00:00+08:00",
        )
    return order


def test_confirming_same_dca_payload_twice_is_idempotent(tmp_path):
    """相同定投事项和成交参数重复提交时，只能写入一次并返回同一交易编号。"""
    # Arrange
    manager = build_manager(tmp_path)
    event_id = prepare_one_daily_event(manager)

    # Act
    first = confirm_dca_event(
        manager,
        event_id,
        actual_date="2026-07-01",
        actual_amount=100,
        actual_nav=2,
        today="2026-07-01",
        now="2026-07-01T15:00:00+08:00",
    )
    retry = confirm_dca_event(
        manager,
        event_id,
        actual_date="2026-07-01",
        actual_amount=100,
        actual_nav=2,
        today="2026-07-01",
        now="2026-07-01T15:05:00+08:00",
    )
    holding = manager.get_holding("000001")

    # Assert
    assert first["ok"] is True
    assert first["idempotent"] is False
    assert retry["ok"] is True
    assert retry["idempotent"] is True
    assert retry["transaction_id"] == first["transaction_id"]
    assert holding["cost"] == 100.0
    assert holding["shares"] == 50.0
    assert len(holding["dca_records"]) == 1
    assert len(holding["execution_records"]) == 1


def test_dca_save_failure_restores_memory_and_disk_snapshot(tmp_path):
    """定投确认写盘后抛错时，内存与磁盘都必须恢复到确认前快照。"""
    # Arrange
    manager = build_manager(tmp_path)
    event_id = prepare_one_daily_event(manager, code="000002")
    before = copy.deepcopy(manager.portfolio)
    original_save = manager.save_portfolio
    save_calls = {"count": 0}

    def fail_after_first_write():
        save_calls["count"] += 1
        original_save()
        if save_calls["count"] == 1:
            raise OSError("simulated portfolio failure")

    manager.save_portfolio = fail_after_first_write

    # Act
    result = confirm_dca_event(
        manager,
        event_id,
        actual_date="2026-07-01",
        actual_amount=100,
        actual_nav=2,
        today="2026-07-01",
        now="2026-07-01T15:00:00+08:00",
    )
    disk_portfolio = load_json_file(manager.config_file, [], strict=True)

    # Assert
    assert save_calls["count"] == 2
    assert result["ok"] is False
    assert result["error_code"] == "persist_failed"
    assert manager.portfolio == before
    assert disk_portfolio == before


def test_confirming_dca_reopens_closed_holding(tmp_path):
    """已清仓基金再次确认定投成交时，必须恢复为开放持仓并清理关闭标记。"""
    # Arrange
    manager = build_manager(tmp_path)
    manager.portfolio = [{
        "code": "000003",
        "name": "已清仓基金",
        "cost": 0,
        "shares": 0,
        "entry_nav": 1.5,
        "add_date": "2025-01-01",
        "status": "closed",
        "closed_at": "2026-06-30 15:00:00",
        "close_reason": "用户移出当前持仓",
        "dca_records": [],
        "execution_records": [],
    }]
    manager.save_portfolio()
    event_id = prepare_one_daily_event(manager, code="000003")

    # Act
    result = confirm_dca_event(
        manager,
        event_id,
        actual_date="2026-07-01",
        actual_amount=100,
        actual_nav=2,
        today="2026-07-01",
        now="2026-07-01T15:00:00+08:00",
    )
    reloaded = build_manager(tmp_path)
    holding = reloaded.get_holding("000003")

    # Assert
    assert result["ok"] is True
    assert holding["status"] == "open"
    assert holding["cost"] == 100.0
    assert holding["shares"] == 50.0
    assert holding["entry_nav"] == 2.0
    assert holding["add_date"] == "2026-07-01"
    assert "closed_at" not in holding
    assert "close_reason" not in holding
    assert [item["code"] for item in reloaded.list_open_holdings()] == ["000003"]


def test_pending_confirmation_recovers_terminal_state_without_duplicate_write(tmp_path):
    """持仓流水已落盘但待确认仍为 pending 时，重试只能补齐终态。"""
    # Arrange
    order = interrupt_pending_confirmation_after_portfolio_write(tmp_path)
    manager = build_manager(tmp_path)
    holding_before = copy.deepcopy(manager.get_holding("000099"))
    orphan_record = holding_before["execution_records"][0]
    assert manager.pending_orders[0]["status"] == "pending"

    # Act
    result = manager.confirm_pending_order(
        order["id"],
        confirmed_amount=100,
        confirmed_profit=0,
        confirmed_nav=2,
        confirmed_date="2026-07-01",
        now="2026-07-01T15:05:00+08:00",
    )
    reloaded = build_manager(tmp_path)
    holding_after = reloaded.get_holding("000099")
    terminal_order = reloaded.pending_orders[0]

    # Assert
    assert result["ok"] is True
    assert result["idempotent"] is True
    assert result["transaction_id"] == orphan_record["transaction_id"]
    assert holding_after == holding_before
    assert holding_after["cost"] == 100.0
    assert holding_after["shares"] == 50.0
    assert len(holding_after["execution_records"]) == 1
    assert terminal_order["status"] == "confirmed"
    assert terminal_order["transaction_id"] == orphan_record["transaction_id"]
    assert terminal_order["confirmed_payload"]["fingerprint"] == orphan_record["payload_fingerprint"]


def test_pending_confirmation_rejects_conflicting_orphan_payload(tmp_path):
    """同一待确认订单已有不同成交参数的持仓流水时，必须精确拒绝且不改账。"""
    # Arrange
    order = interrupt_pending_confirmation_after_portfolio_write(tmp_path)
    manager = build_manager(tmp_path)
    portfolio_before = copy.deepcopy(manager.portfolio)
    pending_before = copy.deepcopy(manager.pending_orders)

    # Act
    result = manager.confirm_pending_order(
        order["id"],
        confirmed_amount=100,
        confirmed_profit=0,
        confirmed_nav=4,
        confirmed_date="2026-07-01",
        now="2026-07-01T15:05:00+08:00",
    )
    reloaded = build_manager(tmp_path)

    # Assert
    assert result["ok"] is False
    assert result["error_code"] == "pending_payload_conflict"
    assert result["conflict"] is True
    assert manager.portfolio == portfolio_before
    assert manager.pending_orders == pending_before
    assert reloaded.portfolio == portfolio_before
    assert reloaded.pending_orders == pending_before


def test_ai_dca_writeback_is_rejected_before_history_or_portfolio_mutation(tmp_path):
    """AI 定投执行不得绕过确认中心，也不得提前读取或写入处理历史。"""
    class TrackingHistory:
        def __init__(self):
            self.calls = []

        def list_records(self, **_kwargs):
            self.calls.append("list")
            return []

        def add_record(self, *_args, **_kwargs):
            self.calls.append("add")
            return {"id": "unexpected"}

    # Arrange
    manager = build_manager(tmp_path)
    manager.portfolio = [{
        "code": "000003",
        "name": "测试基金",
        "cost": 100,
        "shares": 100,
        "entry_nav": 1,
        "dca_records": [],
        "execution_records": [],
    }]
    manager.save_portfolio()
    before = copy.deepcopy(manager.portfolio)
    history = TrackingHistory()

    # Act
    result = persist_decision_handling(
        {"code": "000003", "name": "测试基金", "kind": "dca"},
        "executed",
        executed_amount=100,
        writeback=True,
        portfolio_manager=manager,
        history_manager=history,
        now="2026-07-01T15:00:00+08:00",
    )

    # Assert
    assert result["ok"] is False
    assert result["error_code"] == "dca_confirmation_required"
    assert history.calls == []
    assert manager.portfolio == before
