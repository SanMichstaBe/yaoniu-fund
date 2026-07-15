"""跨 rerun 一次性提示组件契约测试。"""

import pytest

from yaoniu_fund.ui.components import feedback


@pytest.mark.parametrize("level", ["success", "info", "warning", "error"])
def test_queued_flash_renders_once_with_the_exact_supported_level(monkeypatch, level):
    """合法提示必须使用指定级别渲染，并且只能消费一次。"""
    # Arrange
    state = {}
    calls = {name: [] for name in ("success", "info", "warning", "error")}
    monkeypatch.setattr(feedback.st, "session_state", state)
    for name, messages in calls.items():
        monkeypatch.setattr(feedback.st, name, messages.append)

    # Act
    feedback.queue_flash(level, "保存成功")
    first_rendered = feedback.render_queued_flash()
    second_rendered = feedback.render_queued_flash()

    # Assert
    assert first_rendered is True
    assert second_rendered is False
    assert calls[level] == ["保存成功"]
    assert sum(len(messages) for messages in calls.values()) == 1
    assert state == {}


@pytest.mark.parametrize("level", ["SUCCESS", "toast", " success", "", None, 1])
def test_queue_flash_rejects_unsupported_levels_without_mutating_state(monkeypatch, level):
    """提示级别必须精确匹配白名单，非法值不能污染会话状态。"""
    # Arrange
    state = {"existing": "kept"}
    monkeypatch.setattr(feedback.st, "session_state", state)

    # Act
    with pytest.raises(ValueError, match="Unsupported flash level"):
        feedback.queue_flash(level, "不应保存")

    # Assert
    assert state == {"existing": "kept"}


@pytest.mark.parametrize("message", ["", "   ", None, 1])
def test_queue_flash_rejects_invalid_messages_without_mutating_state(monkeypatch, message):
    """提示内容必须是非空字符串，非法内容不能覆盖已有状态。"""
    # Arrange
    state = {"existing": "kept"}
    monkeypatch.setattr(feedback.st, "session_state", state)

    # Act
    with pytest.raises(ValueError, match="Flash message must be a non-empty string"):
        feedback.queue_flash("success", message)

    # Assert
    assert state == {"existing": "kept"}


@pytest.mark.parametrize(
    "payload",
    [
        "broken",
        [],
        {},
        {"level": "success"},
        {"level": "debug", "message": "伪造级别"},
        {"level": "success", "message": ""},
        {"level": "success", "message": 1},
        {"level": "success", "message": "正常内容", "extra": True},
    ],
)
def test_render_queued_flash_safely_discards_malformed_session_data(monkeypatch, payload):
    """会话数据被污染时应静默清理，不能调用任何提示渲染器。"""
    # Arrange
    state = {feedback._FLASH_STATE_KEY: payload}
    calls = []
    monkeypatch.setattr(feedback.st, "session_state", state)
    for name in ("success", "info", "warning", "error"):
        monkeypatch.setattr(feedback.st, name, lambda message, level=name: calls.append((level, message)))

    # Act
    rendered = feedback.render_queued_flash()

    # Assert
    assert rendered is False
    assert calls == []
    assert state == {}
