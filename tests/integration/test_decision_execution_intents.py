"""AI 成交写回意图与本地双账本的幂等集成测试。"""

from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
from yaoniu_fund.application.decision_execution_service import (
    build_decision_execution_intent,
    persist_decision_handling,
)
from yaoniu_fund.application.portfolio_manager import PortfolioManager


def build_manager(tmp_path):
    """使用独立临时账本创建持仓管理器。"""
    return PortfolioManager(
        config_file=str(tmp_path / "portfolio.json"),
        pending_file=str(tmp_path / "pending.json"),
    )


def build_action():
    """返回一条可写回的 AI 加仓动作。"""
    return {
        "kind": "add",
        "kind_label": "加仓",
        "code": "000001",
        "name": "测试基金",
        "headline": "按计划加仓",
    }


def seed_holding(manager):
    """准备一条开放持仓并持久化。"""
    manager.portfolio = [{
        "code": "000001",
        "name": "测试基金",
        "cost": 100,
        "shares": 50,
        "entry_nav": 2,
        "status": "open",
        "execution_records": [],
    }]
    manager.save_portfolio()


def test_same_ui_intent_retry_updates_portfolio_and_history_only_once(tmp_path):
    """同一页面成交意图重复提交时，持仓与处理历史都只能新增一次。"""
    # Arrange
    manager = build_manager(tmp_path)
    seed_holding(manager)
    history = DecisionActionHistoryManager(path=str(tmp_path / "history.json"))
    action = build_action()
    intent = build_decision_execution_intent(
        action,
        100,
        actual_nav=2,
        decision_id="2026-07-14T09:30:00+08:00",
    )

    # Act
    first = persist_decision_handling(
        action,
        "executed",
        executed_amount=100,
        actual_nav=2,
        writeback=True,
        portfolio_manager=manager,
        history_manager=history,
        transaction_id=intent["transaction_id"],
        now="2026-07-14T10:00:00+08:00",
    )
    retry = persist_decision_handling(
        action,
        "executed",
        executed_amount=100,
        actual_nav=2,
        writeback=True,
        portfolio_manager=manager,
        history_manager=history,
        transaction_id=intent["transaction_id"],
        now="2026-07-14T10:05:00+08:00",
    )
    holding = manager.get_holding("000001")
    records = history.list_records(fund_code="000001", user_action="executed")

    # Assert
    assert first["ok"] is True
    assert first["idempotent"] is False
    assert retry["ok"] is True
    assert retry["idempotent"] is True
    assert retry["applied"]["transaction_id"] == intent["transaction_id"]
    assert holding["cost"] == 200.0
    assert holding["shares"] == 100.0
    assert len(holding["execution_records"]) == 1
    assert len(records) == 1
    assert records[0]["transaction_id"] == intent["transaction_id"]


def test_explicit_new_intent_allows_a_second_identical_trade(tmp_path):
    """用户明确新建另一笔相同成交后，两笔独立交易都应保留。"""
    # Arrange
    manager = build_manager(tmp_path)
    seed_holding(manager)
    history = DecisionActionHistoryManager(path=str(tmp_path / "history.json"))
    action = build_action()
    intents = [
        build_decision_execution_intent(
            action,
            100,
            actual_nav=2,
            decision_id="2026-07-14T09:30:00+08:00",
            nonce=nonce,
        )
        for nonce in (0, 1)
    ]

    # Act
    results = [
        persist_decision_handling(
            action,
            "executed",
            executed_amount=100,
            actual_nav=2,
            writeback=True,
            portfolio_manager=manager,
            history_manager=history,
            transaction_id=intent["transaction_id"],
            now="2026-07-14T10:0" + str(index) + ":00+08:00",
        )
        for index, intent in enumerate(intents)
    ]
    holding = manager.get_holding("000001")

    # Assert
    assert [result["idempotent"] for result in results] == [False, False]
    assert holding["cost"] == 300.0
    assert holding["shares"] == 150.0
    assert len(holding["execution_records"]) == 2
    assert len(history.list_records(fund_code="000001", user_action="executed")) == 2


def test_retry_repairs_missing_history_after_portfolio_write_was_already_committed(tmp_path):
    """持仓先落盘而历史缺失时，同一稳定意图重试只能补历史，不能再次加仓。"""
    # Arrange
    manager = build_manager(tmp_path)
    seed_holding(manager)
    history = DecisionActionHistoryManager(path=str(tmp_path / "history.json"))
    action = build_action()
    intent = build_decision_execution_intent(
        action,
        100,
        actual_nav=2,
        decision_id="2026-07-14T09:30:00+08:00",
    )
    applied = manager.apply_decision_execution(
        kind="add",
        code="000001",
        name="测试基金",
        amount=100,
        actual_nav=2,
        transaction_id=intent["transaction_id"],
        executed_at="2026-07-14T10:00:00+08:00",
    )
    assert applied["ok"] is True
    assert manager.get_holding("000001")["cost"] == 200.0
    assert history.list_records() == []

    # Act
    recovered = persist_decision_handling(
        action,
        "executed",
        executed_amount=100,
        actual_nav=2,
        writeback=True,
        portfolio_manager=manager,
        history_manager=history,
        transaction_id=intent["transaction_id"],
        now="2026-07-14T10:05:00+08:00",
    )

    # Assert
    assert recovered["ok"] is True
    assert recovered["idempotent"] is True
    assert manager.get_holding("000001")["cost"] == 200.0
    assert len(manager.get_holding("000001")["execution_records"]) == 1
    records = history.list_records(fund_code="000001", user_action="executed")
    assert len(records) == 1
    assert records[0]["transaction_id"] == intent["transaction_id"]
