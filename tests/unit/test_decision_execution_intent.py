"""AI 成交写回意图的确定性与边界测试。"""

from yaoniu_fund.application.decision_execution_service import (
    build_decision_execution_intent,
)

ACTION = {
    "kind": "add",
    "code": "000001",
    "name": "测试基金",
    "headline": "按计划加仓",
}


def test_same_daily_action_reuses_transaction_id_after_ai_cache_refresh():
    """同日 AI 重新生成且文案变化时，同一成交事实仍应复用交易编号。"""
    # Arrange
    refreshed_action = {**ACTION, "headline": "重新生成后的加仓表述"}

    # Act
    first = build_decision_execution_intent(
        ACTION,
        100,
        actual_nav=2,
        decision_id="2026-07-14T09:30:00+08:00",
    )
    retry = build_decision_execution_intent(
        refreshed_action,
        100,
        actual_nav=2,
        decision_id="2026-07-14T10:05:00+08:00",
    )

    # Assert
    assert first["ok"] is True
    assert retry["transaction_id"] == first["transaction_id"]
    assert retry["payload_fingerprint"] == first["payload_fingerprint"]
    assert retry["state_key"] == first["state_key"]


def test_next_day_action_uses_a_new_transaction_scope():
    """跨到新的交易日后，同样成交事实应进入新的意图作用域。"""
    # Arrange / Act
    first = build_decision_execution_intent(
        ACTION,
        100,
        actual_nav=2,
        decision_id="2026-07-14T09:30:00+08:00",
    )
    next_day = build_decision_execution_intent(
        ACTION,
        100,
        actual_nav=2,
        decision_id="2026-07-15T09:30:00+08:00",
    )

    # Assert
    assert first["transaction_id"] != next_day["transaction_id"]
    assert first["state_key"] != next_day["state_key"]


def test_explicit_nonce_creates_a_distinct_identical_trade_intent():
    """用户明确新建另一笔相同成交时，应生成不同交易编号且保留同一表单状态键。"""
    # Arrange
    kwargs = {
        "actual_nav": 2,
        "decision_id": "2026-07-14T09:30:00+08:00",
    }

    # Act
    first = build_decision_execution_intent(ACTION, 100, nonce=0, **kwargs)
    second = build_decision_execution_intent(ACTION, 100, nonce=1, **kwargs)

    # Assert
    assert first["transaction_id"] != second["transaction_id"]
    assert first["payload_fingerprint"] == second["payload_fingerprint"]
    assert first["state_key"] == second["state_key"]
    assert second["nonce"] == 1


def test_changed_trade_facts_do_not_reuse_previous_transaction_id():
    """实际金额发生变化时，应视为不同成交意图。"""
    # Arrange
    kwargs = {
        "actual_nav": 2,
        "decision_id": "2026-07-14T09:30:00+08:00",
    }

    # Act
    first = build_decision_execution_intent(ACTION, 100, **kwargs)
    changed = build_decision_execution_intent(ACTION, 200, **kwargs)

    # Assert
    assert first["transaction_id"] != changed["transaction_id"]
    assert first["payload_fingerprint"] != changed["payload_fingerprint"]


def test_invalid_nonce_is_rejected_before_creating_transaction_id():
    """非法成交意图序号不得生成可写回的交易编号。"""
    # Arrange / Act
    result = build_decision_execution_intent(
        ACTION,
        100,
        actual_nav=2,
        decision_id="2026-07-14T09:30:00+08:00",
        nonce=-1,
    )

    # Assert
    assert result == {
        "ok": False,
        "error": "成交意图序号无效。",
        "error_code": "invalid_execution_intent_nonce",
    }
