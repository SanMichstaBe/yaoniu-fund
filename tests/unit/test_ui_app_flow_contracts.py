"""个人版主路径的静态编排契约测试。"""

from pathlib import Path

APP_SOURCE = Path(__file__).resolve().parents[2] / "src" / "yaoniu_fund" / "ui" / "app.py"


def _function_source(name: str, next_name: str) -> str:
    source = APP_SOURCE.read_text(encoding="utf-8")
    return source.split("def " + name, 1)[1].split("def " + next_name, 1)[0]


def test_daily_decision_renders_primary_focus_before_market_details_without_second_ai_summary():
    """今日主动作必须先于盘中详情，且不得再发起第二次 AI 总结调用。"""
    # Arrange
    body = _function_source("render_ai_investment_advisor", "show_decision_action_history")

    # Act
    focus_position = body.index("render_advisor_focus_summary")
    market_position = body.index("render_session_desk")

    # Assert
    assert focus_position < market_position
    assert "get_ai_daily_advisor_summary" not in body
    assert "正在生成今日总结" not in body


def test_action_card_uses_fragment_and_portfolio_expanders_do_not_fake_open_state():
    """动作编辑应局部刷新，持仓低频折叠区不得通过会话状态强制展开。"""
    # Arrange
    source = APP_SOURCE.read_text(encoding="utf-8")

    # Act
    action_fragment = "@st.fragment\ndef _render_advisor_action_card"
    stale_state_names = (
        "dca_plan_expander_open",
        "manual_holding_expander_open",
        "holding_import_expander_open",
    )

    # Assert
    assert action_fragment in source
    assert all(state_name not in source for state_name in stale_state_names)


def test_sidebar_keeps_only_stable_navigation_alerts_and_data_refresh():
    """侧栏不得重新塞回建议风格或模块显隐配置。"""
    # Arrange
    body = _function_source("render_app_shell", "show_dashboard")

    # Act
    visible_controls = ("format_func=navigation_page_label", "提醒 ", "更新数据")

    # Assert
    assert all(control in body for control in visible_controls)
    assert "建议风格" not in body
    assert "显示内容（勾选才显示）" not in body
