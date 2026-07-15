"""我的组合持仓管理确认壳测试。"""

import pytest

from yaoniu_fund.ui.components import feedback
from yaoniu_fund.ui.pages import portfolio_management


class FakeContainer:
    """Minimal context manager for Streamlit container mocks."""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False


def install_streamlit_mocks(monkeypatch, *, selected=(), pressed=None, session_state=None):
    """Install deterministic mocks for external Streamlit controls."""
    pressed = pressed or {}
    calls = []
    state = session_state if session_state is not None else {}
    monkeypatch.setattr(portfolio_management.st, "session_state", state)
    monkeypatch.setattr(
        portfolio_management.st,
        "expander",
        lambda label, **kwargs: calls.append(("expander", label, kwargs)) or FakeContainer(),
    )
    monkeypatch.setattr(portfolio_management.st, "spinner", lambda *_args, **_kwargs: FakeContainer())
    monkeypatch.setattr(portfolio_management.st, "columns", lambda _count: [FakeContainer(), FakeContainer()])
    monkeypatch.setattr(portfolio_management.st, "multiselect", lambda *_args, **_kwargs: list(selected))
    monkeypatch.setattr(
        portfolio_management.st,
        "button",
        lambda label, **_kwargs: bool(pressed.get(label, False)),
    )
    monkeypatch.setattr(portfolio_management.st, "markdown", lambda body, **_kwargs: calls.append(("markdown", body)))
    monkeypatch.setattr(portfolio_management.st, "caption", lambda body, **_kwargs: calls.append(("caption", body)))
    monkeypatch.setattr(portfolio_management.st, "success", lambda body, **_kwargs: calls.append(("success", body)))
    monkeypatch.setattr(portfolio_management.st, "warning", lambda body, **_kwargs: calls.append(("warning", body)))
    monkeypatch.setattr(portfolio_management.st, "error", lambda body, **_kwargs: calls.append(("error", body)))
    monkeypatch.setattr(portfolio_management.st, "rerun", lambda: calls.append(("rerun", None)))
    return state, calls


def test_holding_options_and_selected_codes_preserve_code_boundary():
    """持仓名称包含分隔符时，删除参数仍应只取最前面的基金代码。"""
    # Arrange
    holdings = [{"code": "000001", "name": "测试 - 基金"}, {"code": "000002", "name": "第二只"}]

    # Act
    options = portfolio_management.build_holding_options(holdings)
    codes = portfolio_management.parse_selected_holding_codes(options)

    # Assert
    assert options == ("000001 - 测试 - 基金", "000002 - 第二只")
    assert codes == ("000001", "000002")


def test_missing_clear_handler_blocks_before_render(monkeypatch):
    """缺少清空 handler 时，应在显示任何破坏性控件前阻断。"""
    # Arrange
    _state, calls = install_streamlit_mocks(monkeypatch)
    handlers = {"remove_holdings": lambda _codes: None}

    # Act
    def render_without_clear_handler():
        return portfolio_management.render_portfolio_management([], handlers)

    # Assert
    with pytest.raises(KeyError, match="页面编排缺少处理函数：clear_all_holdings"):
        render_without_clear_handler()
    assert calls == []


def test_delete_holding_delegates_codes_and_reruns(monkeypatch):
    """确认删除时，应把代码交给外部 handler，展示结果后立即刷新。"""
    # Arrange
    state, calls = install_streamlit_mocks(
        monkeypatch,
        selected=("000001 - 测试基金",),
        pressed={"确认删除": True},
    )
    handler_calls = []
    handlers = {
        "remove_holdings": lambda codes: handler_calls.append(tuple(codes))
        or portfolio_management.PortfolioActionResult("success", "已删除 1 只基金", should_rerun=True),
        "clear_all_holdings": lambda: None,
    }

    # Act
    portfolio_management.render_portfolio_management(
        [{"code": "000001", "name": "测试基金"}],
        handlers,
    )

    # Assert
    assert handler_calls == [("000001",)]
    assert state[feedback._FLASH_STATE_KEY] == {"level": "success", "message": "已删除 1 只基金"}
    assert calls[-1] == ("rerun", None)
    assert ("expander", "管理持仓", {"expanded": False}) in calls
    assert "manage_holdings_expander_open" not in state


def test_management_expander_stays_collapsed_across_reruns(monkeypatch):
    """重复渲染持仓管理时，折叠区必须保持默认折叠且不得持久化伪展开状态。"""
    # Arrange
    state, calls = install_streamlit_mocks(monkeypatch)
    handlers = {
        "remove_holdings": lambda _codes: None,
        "clear_all_holdings": lambda: None,
    }

    # Act
    portfolio_management.render_portfolio_management([], handlers)
    portfolio_management.render_portfolio_management([], handlers)

    # Assert
    assert [call for call in calls if call[0] == "expander"] == [
        ("expander", "管理持仓", {"expanded": False}),
        ("expander", "管理持仓", {"expanded": False}),
    ]
    assert "manage_holdings_expander_open" not in state


def test_invalid_delete_result_blocks_refresh(monkeypatch):
    """删除 handler 返回非法结果时，应明确报错且不能刷新掩盖契约问题。"""
    # Arrange
    _state, calls = install_streamlit_mocks(
        monkeypatch,
        selected=("000001 - 测试基金",),
        pressed={"确认删除": True},
    )
    handlers = {
        "remove_holdings": lambda _codes: None,
        "clear_all_holdings": lambda: None,
    }

    # Act
    def render_invalid_result():
        return portfolio_management.render_portfolio_management(
            [{"code": "000001", "name": "测试基金"}],
            handlers,
        )

    # Assert
    with pytest.raises(TypeError, match="持仓管理 handler 必须返回 PortfolioActionResult"):
        render_invalid_result()
    assert ("rerun", None) not in calls


def test_first_clear_click_only_arms_confirmation(monkeypatch):
    """首次点击清空只能进入确认态，绝不能直接调用清空 handler。"""
    # Arrange
    state, calls = install_streamlit_mocks(monkeypatch, pressed={"清空全部持仓": True})
    clear_calls = []
    handlers = {
        "remove_holdings": lambda _codes: None,
        "clear_all_holdings": lambda: clear_calls.append("clear"),
    }

    # Act
    portfolio_management.render_portfolio_management([], handlers)

    # Assert
    assert clear_calls == []
    assert state["confirm_clear_all"] is True
    assert calls[-1] == ("rerun", None)


def test_confirmed_clear_success_resets_confirmation_and_reruns(monkeypatch):
    """二次确认清空成功后，应复位确认态、展示备份结果并刷新。"""
    # Arrange
    state, calls = install_streamlit_mocks(
        monkeypatch,
        pressed={"再次确认清空": True},
        session_state={"confirm_clear_all": True},
    )
    handlers = {
        "remove_holdings": lambda _codes: None,
        "clear_all_holdings": lambda: portfolio_management.PortfolioActionResult(
            "success",
            "已清空 2 只持仓，旧数据已备份",
            should_rerun=True,
            reset_clear_confirmation=True,
        ),
    }

    # Act
    portfolio_management.render_portfolio_management([], handlers)

    # Assert
    assert state["confirm_clear_all"] is False
    assert state[feedback._FLASH_STATE_KEY] == {
        "level": "success",
        "message": "已清空 2 只持仓，旧数据已备份",
    }
    assert calls[-1] == ("rerun", None)


def test_uncertain_clear_failure_keeps_confirmation_and_does_not_rerun(monkeypatch):
    """清空失败且状态不确定时，应停留在确认页并阻止自动刷新掩盖错误。"""
    # Arrange
    state, calls = install_streamlit_mocks(
        monkeypatch,
        pressed={"再次确认清空": True},
        session_state={"confirm_clear_all": True},
    )
    message = "清空失败且自动回滚不完整，请停止继续写账并从备份核对"
    handlers = {
        "remove_holdings": lambda _codes: None,
        "clear_all_holdings": lambda: portfolio_management.PortfolioActionResult("error", message),
    }

    # Act
    portfolio_management.render_portfolio_management([], handlers)

    # Assert
    assert state["confirm_clear_all"] is True
    assert ("error", message) in calls
    assert ("rerun", None) not in calls


def test_cancel_clear_resets_confirmation_without_calling_handler(monkeypatch):
    """取消二次确认时，应复位状态并且绝不调用清空 handler。"""
    # Arrange
    state, calls = install_streamlit_mocks(
        monkeypatch,
        pressed={"取消": True},
        session_state={"confirm_clear_all": True},
    )
    clear_calls = []
    handlers = {
        "remove_holdings": lambda _codes: None,
        "clear_all_holdings": lambda: clear_calls.append("clear"),
    }

    # Act
    portfolio_management.render_portfolio_management([], handlers)

    # Assert
    assert clear_calls == []
    assert state["confirm_clear_all"] is False
    assert calls[-1] == ("rerun", None)
