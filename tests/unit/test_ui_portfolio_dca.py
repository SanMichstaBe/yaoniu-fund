"""我的组合定投历史只读模型测试。"""

from yaoniu_fund.ui.pages import portfolio_dca


class FakeContainer:
    """Minimal context manager for Streamlit container mocks."""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False


def test_dca_plan_save_failure_returns_error_without_refresh():
    """定投服务保存失败时，页面不得伪装成已更新或触发刷新。"""
    # Arrange
    result = {"ok": False, "error": "基金代码不能为空", "error_code": "invalid_plan"}

    # Act
    feedback = portfolio_dca.build_dca_plan_save_feedback(
        result,
        code="   ",
        frequency_label="每日",
    )

    # Assert
    assert feedback == portfolio_dca.DCAPlanSaveFeedback(
        level="error",
        message="基金代码不能为空",
        should_rerun=False,
    )


def test_new_dca_plan_success_reports_created_and_refreshes():
    """首次保存定投计划成功时，应显示已创建并允许刷新。"""
    # Arrange
    result = {"ok": True, "created_holding": True, "created_plan": True}

    # Act
    feedback = portfolio_dca.build_dca_plan_save_feedback(
        result,
        code="000001",
        frequency_label="每周",
    )

    # Assert
    assert feedback == portfolio_dca.DCAPlanSaveFeedback(
        level="success",
        message="已创建 000001 的每周定投计划",
        should_rerun=True,
    )


def test_existing_dca_plan_success_reports_updated():
    """已有计划保存成功时，应明确显示已更新而不是已创建。"""
    # Arrange
    result = {"ok": True, "created_holding": False, "created_plan": False}

    # Act
    feedback = portfolio_dca.build_dca_plan_save_feedback(
        result,
        code="000001",
        frequency_label="每月",
    )

    # Assert
    assert feedback.message == "已更新 000001 的每月定投计划"
    assert feedback.level == "success"
    assert feedback.should_rerun is True


def test_dca_history_view_separates_plan_counts_and_record_provenance():
    """计划统计应只计当前计划事项，同时保留全部事项历史和旧流水口径。"""
    # Arrange
    portfolio = [
        {
            "code": "000001",
            "name": "测试基金",
            "dca_plan": {
                "plan_id": "plan-new",
                "frequency": "weekly",
                "day_of_week": 2,
                "amount": 500,
                "start_date": "2026-07-01",
                "enabled": True,
            },
            "dca_events": [
                {"plan_id": "plan-new", "code": "000001", "scheduled_date": "2026-07-12", "status": "pending"},
                {"plan_id": "plan-old", "code": "000001", "scheduled_date": "2026-07-11", "status": "confirmed"},
            ],
            "dca_records": [
                {
                    "type": "confirmed_dca",
                    "status": "confirmed",
                    "date": "2026-07-11",
                    "scheduled_date": "2026-07-10",
                    "amount": 500,
                },
                {"type": "auto_dca", "date": "2026-07-01", "amount": 300},
            ],
        }
    ]

    # Act
    view = portfolio_dca.build_dca_history_view(portfolio)

    # Assert
    assert view.codes_with_plans == ("000001",)
    assert view.plan_rows[0]["频率"] == "每周(周三)"
    assert view.plan_rows[0]["待确认"] == 1
    assert view.plan_rows[0]["已确认成交"] == 0
    assert view.plan_rows[0]["确认流水"] == 1
    assert view.plan_rows[0]["未核验旧记录"] == 1
    assert [row["计划日"] for row in view.event_rows] == ["2026-07-12", "2026-07-11"]
    assert view.record_rows[0]["记录口径"] == "用户确认实际执行"
    assert view.record_rows[1]["记录口径"] == "历史自动补记（未核验成交）"


def test_dca_history_view_ignores_invalid_record_and_event_collections():
    """records/events 不是列表时，应按空集合处理而不是遍历脏结构。"""
    # Arrange
    portfolio = [
        {
            "code": "000001",
            "name": "测试基金",
            "dca_plan": {"frequency": "monthly", "day_of_month": 31, "daily_amount": 200, "enabled": False},
            "dca_events": {"status": "pending"},
            "dca_records": "invalid",
        }
    ]

    # Act
    view = portfolio_dca.build_dca_history_view(portfolio)

    # Assert
    assert view.plan_rows[0]["频率"] == "每月(31日)"
    assert view.plan_rows[0]["金额"] == 200
    assert view.plan_rows[0]["状态"] == "暂停"
    assert view.event_rows == ()
    assert view.record_rows == ()


def test_dca_event_unknown_status_is_explicit():
    """未知事项状态必须显示状态异常，不能误判为待确认。"""
    # Arrange
    event = {"code": "000001", "scheduled_date": "2026-07-13", "status": "mystery"}

    # Act
    row = portfolio_dca.build_dca_event_history_row(event)

    # Assert
    assert row["状态"] == "状态异常"
    assert row["基金代码"] == "000001"


def test_render_empty_dca_history_does_not_call_management(monkeypatch):
    """没有任何定投历史时，不应渲染折叠区或加载管理动作。"""
    # Arrange
    calls = []
    monkeypatch.setattr(portfolio_dca.st, "session_state", {})
    monkeypatch.setattr(portfolio_dca.st, "expander", lambda *_args, **_kwargs: calls.append("expander"))
    view = portfolio_dca.DCAHistoryView((), (), (), ())

    # Act
    portfolio_dca.render_dca_history(view, manage_plans=lambda _codes: calls.append("manage"))

    # Assert
    assert calls == []


def test_render_dca_history_delegates_management_after_read_only_tables(monkeypatch):
    """有计划时，应先展示只读表，再把基金代码交给外部管理 handler。"""
    # Arrange
    calls = []
    expander_calls = []
    monkeypatch.setattr(
        portfolio_dca.st,
        "expander",
        lambda label, **kwargs: expander_calls.append((label, kwargs)) or FakeContainer(),
    )
    monkeypatch.setattr(portfolio_dca.st, "caption", lambda *_args, **_kwargs: calls.append("caption"))
    monkeypatch.setattr(portfolio_dca.st, "markdown", lambda body, **_kwargs: calls.append(("markdown", body)))
    monkeypatch.setattr(portfolio_dca.st, "dataframe", lambda *_args, **_kwargs: calls.append("dataframe"))
    view = portfolio_dca.DCAHistoryView(
        plan_rows=({"基金代码": "000001"},),
        event_rows=({"状态": "待确认"},),
        record_rows=({"记录口径": "用户确认实际执行"},),
        codes_with_plans=("000001",),
    )

    # Act
    portfolio_dca.render_dca_history(view, manage_plans=lambda codes: calls.append(("manage", tuple(codes))))

    # Assert
    assert expander_calls == [("定投计划与流水", {"expanded": False})]
    assert calls[-1] == ("manage", ("000001",))
    assert calls.count("dataframe") == 3
    assert calls.index("dataframe") < len(calls) - 1


def test_render_dca_history_does_not_persist_fake_expander_state(monkeypatch):
    """页面刷新时，定投折叠区必须保持默认折叠且不得写入伪展开状态。"""
    # Arrange
    state = {}
    expander_calls = []
    monkeypatch.setattr(portfolio_dca.st, "session_state", state)
    monkeypatch.setattr(
        portfolio_dca.st,
        "expander",
        lambda label, **kwargs: expander_calls.append((label, kwargs)) or FakeContainer(),
    )
    monkeypatch.setattr(portfolio_dca.st, "caption", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(portfolio_dca.st, "dataframe", lambda *_args, **_kwargs: None)
    view = portfolio_dca.DCAHistoryView(
        plan_rows=({"基金代码": "000001"},),
        event_rows=(),
        record_rows=(),
        codes_with_plans=(),
    )

    # Act
    portfolio_dca.render_dca_history(view, manage_plans=lambda _codes: None)
    portfolio_dca.render_dca_history(view, manage_plans=lambda _codes: None)

    # Assert
    assert expander_calls == [
        ("定投计划与流水", {"expanded": False}),
        ("定投计划与流水", {"expanded": False}),
    ]
    assert "dca_expander_open" not in state
