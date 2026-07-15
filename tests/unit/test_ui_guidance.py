"""只读决策引导组件契约测试。"""

from yaoniu_fund.ui.components import guidance


def capture_markdown(monkeypatch):
    """Capture Streamlit markdown calls."""
    calls = []

    def fake_markdown(body, **kwargs):
        calls.append((body, kwargs))

    monkeypatch.setattr(guidance.st, "markdown", fake_markdown)
    return calls


def test_conflict_banner_keeps_ai_as_the_only_decision_source(monkeypatch):
    """本地材料提示必须明确以 AI 结论为准，不能形成第二套建议。"""
    # Arrange
    messages = []
    monkeypatch.setattr(guidance.st, "warning", messages.append)

    # Act
    guidance.render_local_conflict_banner()

    # Assert
    assert messages == [
        "以下若与上方 AI 结论不一致，**以 AI 结论为准**。"
        "本区只是账本、阈值与算术，不是第二套推荐。"
    ]


def test_cold_start_guide_skips_rendering_when_prerequisites_are_ready(monkeypatch):
    """AI 与持仓均就绪时不应重复渲染冷启动引导。"""
    # Arrange
    calls = capture_markdown(monkeypatch)

    # Act
    guidance.render_cold_start_guide(ai_enabled=True, has_holdings=True)

    # Assert
    assert calls == []


def test_cold_start_guide_marks_only_missing_prerequisites_as_active(monkeypatch):
    """冷启动步骤应精确区分缺失项与已完成项。"""
    # Arrange
    calls = capture_markdown(monkeypatch)

    # Act
    guidance.render_cold_start_guide(ai_enabled=False, has_holdings=True)

    # Assert
    assert len(calls) == 4
    assert calls[0] == ("### 3 步上手", {})
    assert "state-bearish" in calls[1][0]
    assert "启用远程 AI" in calls[1][0]
    assert "state-bullish" in calls[2][0]
    assert "录入 1～3 只持仓" in calls[2][0]
    assert calls[1][1] == {"unsafe_allow_html": True}
    assert calls[2][1] == {"unsafe_allow_html": True}
    assert calls[3][1] == {"unsafe_allow_html": True}


def test_ai_status_escapes_unknown_provider_labels(monkeypatch):
    """未知 provider 名称进入 HTML 状态卡时必须转义。"""
    # Arrange
    calls = capture_markdown(monkeypatch)
    provider = '<img src=x onerror="alert(1)">'
    config = {"provider": provider, "remote_enabled": True}

    # Act
    guidance.render_ai_decision_status(config)

    # Assert
    assert len(calls) == 1
    body, kwargs = calls[0]
    assert provider not in body
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in body
    assert "state-bullish" in body
    assert 'class="positive"' in body
    assert kwargs == {"unsafe_allow_html": True}


def test_beginner_steps_render_each_unready_state_without_trade_fallback(monkeypatch):
    """准备不足时应展示暂停与事实说明，不能生成本地买卖结论。"""
    # Arrange
    calls = capture_markdown(monkeypatch)

    # Act
    guidance.render_beginner_decision_steps(
        has_holdings=False,
        has_invest_amount=False,
        ai_enabled=False,
    )

    # Assert
    assert len(calls) == 1
    body, kwargs = calls[0]
    assert body.count('class="guide-step"') == 3
    assert "还没有持仓，AI 会先从候选观察开始" in body
    assert "未填写金额时只给方向，不生成买入/加仓金额" in body
    assert "AI 未启用时暂停，不生成买卖结论" in body
    assert kwargs == {"unsafe_allow_html": True}
