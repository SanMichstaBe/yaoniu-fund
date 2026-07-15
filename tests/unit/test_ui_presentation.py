"""无状态 UI 展示模型与格式化契约测试。"""

import copy

from yaoniu_fund.ui.presentation import (
    _advisor_float,
    _advisor_money,
    _advisor_percent,
    _confidence_badge_text,
    _resolve_executed_amount,
    _source_state,
    ai_decision_status,
    build_decision_history_rows,
    esc,
    format_history_percent,
    normalize_alerts_for_display,
    parse_upgrade_notes,
    portfolio_signed_number,
    portfolio_tone,
    signal_meta,
)


def test_html_escape_blocks_markup_in_custom_ui():
    """自定义 HTML 展示前必须转义标签、引号和连接符。"""
    # Arrange
    raw_value = '<script data-x="1">&</script>'

    # Act
    escaped = esc(raw_value)

    # Assert
    assert escaped == (
        "&lt;script data-x=&quot;1&quot;&gt;&amp;&lt;/script&gt;"
    )


def test_profit_format_normalizes_negative_zero_and_keeps_sign():
    """收益格式应消除负零，同时为真实正收益保留加号。"""
    # Arrange
    values = (-0.004, 12.3, -12.3)

    # Act
    formatted = [portfolio_signed_number(value, 2) for value in values]

    # Assert
    assert formatted == ["0.00", "+12.30", "-12.30"]


def test_profit_tone_uses_china_market_color_semantics():
    """正收益、负收益和零值必须映射到稳定的中国市场样式类。"""
    # Arrange
    values = (1, -1, 0)

    # Act
    tones = [portfolio_tone(value) for value in values]

    # Assert
    assert tones == ["positive", "negative", "neutral-value"]


def test_upgrade_parser_stops_before_archive_and_honors_limit():
    """升级看板只读取当前版本区，不能把历史旧编号混入首页。"""
    # Arrange
    markdown = """
## v6.5.9 - 2026-07-13（UI 基础包）

### 升级主题

首批无状态组件迁移

- 页面头迁移
- 展示模型迁移

## v6.5.8 - 2026-07-13

### 升级主题

上一版本

- 上一条

## 历史旧编号归档

## v2.18 - 2026-06-22

- 不应出现
"""

    # Act
    notes = parse_upgrade_notes(markdown, limit=1)

    # Assert
    assert notes == [{
        "title": "v6.5.9 - 2026-07-13（UI 基础包）",
        "theme": "首批无状态组件迁移",
        "bullets": ["页面头迁移", "展示模型迁移"],
    }]


def test_ai_status_requires_enabled_remote_provider():
    """仅 remote_enabled 且 provider 非 local 时才能显示 AI 已启用。"""
    # Arrange
    disabled_config = {"provider": "local", "remote_enabled": True}
    enabled_config = {
        "provider": "openai",
        "remote_enabled": True,
        "openai_model": "gpt-test",
    }

    # Act
    disabled = ai_decision_status(disabled_config)
    enabled = ai_decision_status(enabled_config)

    # Assert
    assert disabled["enabled"] is False
    assert disabled["label"] == "AI 未启用"
    assert enabled["enabled"] is True
    assert enabled["label"] == "OpenAI"
    assert enabled["model"] == "gpt-test"


def test_alert_normalization_merges_conflict_without_mutating_input():
    """市场高低位冲突只保留一条事实提醒，且不得修改原始提醒对象。"""
    # Arrange
    alerts = [
        {"id": "low", "fund_code": "MARKET", "message": "市场处于低位区域", "read": False},
        {"id": "high", "fund_code": "MARKET", "message": "市场处于高位区域", "read": False},
        "broken-row",
        {
            "id": "fund",
            "fund_code": "000001",
            "message": "系统建议“优质买点”",
            "details": {"recommendation": "推荐买入"},
        },
    ]
    before = copy.deepcopy(alerts)

    # Act
    normalized = normalize_alerts_for_display(alerts)

    # Assert
    assert alerts == before
    assert len(normalized) == 2
    assert [item["type"] for item in normalized if item.get("fund_code") == "MARKET"] == ["市场分歧提醒"]
    fund = next(item for item in normalized if item.get("id") == "fund")
    assert fund["message"] == "深度标签「深回调且趋势企稳」"
    assert fund["details"]["recommendation"] == "回调特征（事实）"


def test_signal_meta_falls_back_to_neutral_style():
    """未知信号应保留原标签但使用中性样式，避免渲染异常。"""
    # Arrange
    signals = ("bullish", "custom")

    # Act
    metadata = [signal_meta(signal) for signal in signals]

    # Assert
    assert metadata == [("偏强", "state-bullish"), ("custom", "state-neutral")]


def test_history_percent_rejects_non_finite_values():
    """历史收益展示必须拒绝 NaN/Inf，避免页面出现伪数值。"""
    # Arrange
    values = (0.1234, None, float("nan"), float("inf"), "unknown")

    # Act
    formatted = [format_history_percent(value) for value in values]

    # Assert
    assert formatted == ["12.34%", "N/A", "N/A", "N/A", "unknown"]


def test_decision_history_rows_skip_broken_records_and_sanitize_fields():
    """决策历史表应跳过非对象记录并安全处理脏字段。"""
    # Arrange
    records = [
        "broken-row",
        {
            "created_at": "2026-07-13T09:30:00+08:00",
            "fund_code": 1,
            "fund_name": 2,
            "advisor_kind_label": "加仓",
            "headline": "按计划执行",
            "user_action_label": None,
            "executed_amount": float("nan"),
            "confidence": "broken-confidence",
            "user_note": 3,
        },
    ]

    # Act
    rows = build_decision_history_rows(records)

    # Assert
    assert rows == [{
        "处理时间": "2026-07-13 09:30",
        "基金": "2（1）",
        "AI结论": "加仓 · 按计划执行",
        "用户动作": "",
        "实际金额": "",
        "可信度": "",
        "备注": "3",
    }]


def test_resolved_execution_amount_only_accepts_finite_executed_values():
    """仅已执行动作可保留有限金额，其他动作和非有限值必须归零。"""
    # Arrange
    cases = [
        ("executed", "1234.5"),
        ("skipped", 1234.5),
        ("executed", "invalid"),
        ("executed", float("nan")),
        ("executed", float("inf")),
    ]

    # Act
    amounts = [_resolve_executed_amount(action, amount) for action, amount in cases]

    # Assert
    assert amounts == [1234.5, 0.0, 0.0, 0.0, 0.0]


def test_confidence_badge_normalizes_scalar_and_collection_reasons():
    """可信度 reasons 必须整体展示，并为无序集合提供稳定顺序。"""
    # Arrange
    scalar = {"confidence": {"label": "中可信", "reasons": "净值偏旧"}}
    multiple = {"confidence": {"label": "低可信", "reasons": ["数据缺失", "新闻失败"]}}
    unordered = {"confidence": {"label": "低可信", "reasons": {"B", "A"}}}

    # Act
    scalar_text = _confidence_badge_text(scalar)
    multiple_text = _confidence_badge_text(multiple)
    unordered_text = _confidence_badge_text(unordered)

    # Assert
    assert scalar_text == "中可信：净值偏旧"
    assert multiple_text == "低可信：数据缺失；新闻失败"
    assert unordered_text == "低可信：A；B"


def test_advisor_number_formatters_fall_back_for_non_finite_values():
    """顾问金额和占比展示遇到非有限值时必须使用安全默认值。"""
    # Arrange
    values = (float("nan"), float("inf"), "broken")

    # Act
    number = _advisor_float(values[0], default=2)
    money = _advisor_money(values[1])
    percent = _advisor_percent(values[2])

    # Assert
    assert number == 2.0
    assert money == "0 元"
    assert percent == "0.0%"


def test_source_state_distinguishes_missing_degraded_and_available_data():
    """数据源状态必须区分未取到、降级与可用三种事实。"""
    # Arrange
    cases = [
        None,
        {"available": False, "message": "接口超时"},
        {"fallback_reason": "使用缓存"},
        {"headline": "净值已更新"},
    ]

    # Act
    states = [_source_state(case) for case in cases]

    # Assert
    assert states == [
        ("未取到", "本次未返回可用数据"),
        ("降级", "接口超时"),
        ("降级", "使用缓存"),
        ("可用", "净值已更新"),
    ]
