"""我的组合本地事实副作用分层测试。"""

import pytest

from yaoniu_fund.ui.pages import portfolio_facts


class _FakeFigure:
    """记录 Plotly 图表配置调用。"""

    def __init__(self):
        self.trace_options = None
        self.layout_options = None

    def update_traces(self, **kwargs):
        self.trace_options = kwargs

    def update_layout(self, **kwargs):
        self.layout_options = kwargs


class _FakeColumn:
    """模拟 Streamlit 列上下文。"""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class _FakeSpinner:
    """模拟 Streamlit spinner 上下文。"""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class _FakeExpander:
    """模拟 Streamlit expander 上下文。"""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class _FakeStreamlit:
    """隔离只读渲染测试中的 Streamlit 副作用。"""

    def __init__(self):
        self.markdowns = []
        self.warnings = []
        self.captions = []
        self.figures = []
        self.dataframes = []
        self.infos = []
        self.successes = []
        self.selectbox_values = {}
        self.number_input_values = {}
        self.button_values = {}
        self.spinner_messages = []
        self.writes = []
        self.expanders = []
        self.session_state = {}

    def markdown(self, body, **kwargs):
        self.markdowns.append((body, kwargs))

    def warning(self, body):
        self.warnings.append(body)

    def caption(self, body):
        self.captions.append(body)

    def plotly_chart(self, figure, **kwargs):
        self.figures.append((figure, kwargs))

    def columns(self, spec):
        count = spec if isinstance(spec, int) else len(spec)
        return [_FakeColumn() for _index in range(count)]

    def selectbox(self, label, options, index=0, **_kwargs):
        return self.selectbox_values.get(label, options[index])

    def number_input(self, label, value=0, **_kwargs):
        return self.number_input_values.get(label, value)

    def dataframe(self, value, **kwargs):
        self.dataframes.append((value, kwargs))

    def info(self, body):
        self.infos.append(body)

    def success(self, body):
        self.successes.append(body)

    def button(self, label, **_kwargs):
        return self.button_values.get(label, False)

    def spinner(self, message):
        self.spinner_messages.append(message)
        return _FakeSpinner()

    def write(self, body):
        self.writes.append(body)

    def expander(self, label, **kwargs):
        self.expanders.append((label, kwargs))
        return _FakeExpander()


def _analysis(total_profit=200.0):
    """构造稳定的组合结构事实。"""
    return {
        "categories": {
            "宽基<script>": {"pct": 60.0, "count": 2, "value": 12000.0},
        },
        "risk": {
            "total_value": 20000.0,
            "total_profit": total_profit,
            "total_pct": total_profit / 200.0,
            "max_single_pct": 35.5,
        },
    }


def test_structure_renderer_loads_and_renders_read_only_facts_in_order(monkeypatch):
    """只读渲染壳应按资产配置、组合结构顺序加载并展示事实。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    fake_figure = _FakeFigure()
    pie_calls = []
    analysis = _analysis()
    analysis["suggestions"] = [
        {"type": "warning", "title": "集中度", "detail": "单只占比较高"},
        {"type": "info", "title": "观察", "detail": "仅列事实"},
    ]

    def load_allocation():
        calls.append("allocation")
        return {"宽基": 60.0, "债券": 40.0}

    def load_analysis():
        calls.append("analysis")
        return analysis

    def build_pie(**kwargs):
        pie_calls.append(kwargs)
        return fake_figure

    monkeypatch.setattr(portfolio_facts, "st", fake_st)
    monkeypatch.setattr(portfolio_facts.px, "pie", build_pie)

    # Act
    result = portfolio_facts.render_portfolio_structure_facts(load_allocation, load_analysis)

    # Assert
    assert result is analysis
    assert calls == ["allocation", "analysis"]
    assert pie_calls == [{
        "values": [60.0, 40.0],
        "names": ["宽基", "债券"],
        "color_discrete_sequence": list(portfolio_facts.ALLOCATION_COLORS),
    }]
    assert fake_figure.trace_options == {"textposition": "inside", "textinfo": "percent+label"}
    assert fake_figure.layout_options["height"] == 360
    assert fake_st.figures == [(fake_figure, {"use_container_width": True})]
    assert fake_st.warnings == ["**集中度**\n\n单只占比较高"]
    assert fake_st.captions == ["**观察**：仅列事实"]
    assert any("资产配置" in body for body, _kwargs in fake_st.markdowns)
    assert any("组合结构事实" in body for body, _kwargs in fake_st.markdowns)


def test_structure_renderer_handles_empty_facts_without_chart(monkeypatch):
    """资产配置和结构均为空时，应保留区段标题但不生成空图。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    def load_allocation():
        calls.append("allocation")
        return {}

    def load_analysis():
        calls.append("analysis")
        return None

    # Act
    result = portfolio_facts.render_portfolio_structure_facts(load_allocation, load_analysis)

    # Assert
    assert result is None
    assert calls == ["allocation", "analysis"]
    assert fake_st.figures == []
    assert len(fake_st.markdowns) == 2


@pytest.mark.parametrize(
    ("allocation_loader", "analysis_loader", "expected_message"),
    [
        (None, lambda: None, "资产配置 loader 不可调用"),
        (lambda: {}, None, "组合结构 loader 不可调用"),
    ],
)
def test_structure_renderer_rejects_invalid_loaders_before_ui(
    monkeypatch,
    allocation_loader,
    analysis_loader,
    expected_message,
):
    """任一 loader 不可调用时，应在渲染标题前精确阻断。"""
    # Arrange
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    # Act / Assert
    with pytest.raises(TypeError, match=expected_message):
        portfolio_facts.render_portfolio_structure_facts(allocation_loader, analysis_loader)
    assert fake_st.markdowns == []


def test_structure_renderer_propagates_allocation_failure_without_loading_analysis(monkeypatch):
    """资产配置读取失败时，不应继续加载后续组合分析。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    def load_allocation():
        calls.append("allocation")
        raise RuntimeError("allocation failed")

    def load_analysis():
        calls.append("analysis")
        return _analysis()

    # Act / Assert
    with pytest.raises(RuntimeError, match="allocation failed"):
        portfolio_facts.render_portfolio_structure_facts(load_allocation, load_analysis)
    assert calls == ["allocation"]
    assert len(fake_st.markdowns) == 1


def test_rebalance_risk_renderer_keeps_calculation_and_configuration_order(monkeypatch):
    """再平衡和风险预算应先后计算，并在展示后调用配置 handler。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    fake_st.selectbox_values["目标组合"] = "均衡型"
    fake_st.number_input_values["最小调整金额 (元)"] = 800
    monkeypatch.setattr(portfolio_facts, "st", fake_st)
    plan = {
        "summary": "需要调整 1 项",
        "rows": [{
            "资产类别": "宽基",
            "当前占比": 40.0,
            "目标占比": 50.0,
            "偏离": -10.0,
            "建议金额": 2000.0,
            "建议动作": "补足",
        }],
    }
    budget = {
        "headline": "存在超配",
        "categories": [{
            "category": "行业",
            "status": "over",
            "status_label": "超配",
            "current_pct": 40.0,
            "target_pct": 20.0,
            "usage_pct": 200.0,
        }],
        "over_funds": [{"name": "行业基金", "weight": 30.0}],
        "single_fund_cap": 25.0,
    }

    def build_rebalance(profile, min_trade_amount):
        calls.append(("rebalance", profile, min_trade_amount))
        return plan

    def build_budget(profile):
        calls.append(("budget", profile))
        return budget

    def render_configuration():
        calls.append(("configuration",))

    # Act
    result = portfolio_facts.render_rebalance_risk_facts(
        {"保守型": {}, "均衡型": {}},
        build_rebalance,
        build_budget,
        render_configuration,
    )

    # Assert
    assert result is plan
    assert calls == [
        ("rebalance", "均衡型", 800),
        ("budget", "均衡型"),
        ("configuration",),
    ]
    assert fake_st.warnings == ["存在超配"]
    assert fake_st.successes == []
    assert fake_st.infos == ["正数=相对目标偏少，负数=相对目标偏多（算术事实）。是否调仓由远程 AI 判断，不会自动交易。"]
    assert len(fake_st.dataframes) == 2
    assert fake_st.dataframes[0][0].to_dict("records")[0]["目标差额(元)"] == "+2,000"
    assert fake_st.captions[-1] == "⚠️ 单只超过 25% 上限：行业基金 30.0%"


def test_rebalance_risk_renderer_handles_empty_rows_and_safe_budget(monkeypatch):
    """没有调整项且预算达标时，不应展示调整提示或超配警告。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    # Act
    result = portfolio_facts.render_rebalance_risk_facts(
        {"保守型": {}, "均衡型": {}},
        lambda _profile, _amount: {"summary": "无需调整", "rows": []},
        lambda _profile: {
            "headline": "预算达标",
            "categories": [],
            "over_funds": [],
            "single_fund_cap": 25.0,
        },
        lambda: calls.append("configuration"),
    )

    # Assert
    assert result == {"summary": "无需调整", "rows": []}
    assert calls == ["configuration"]
    assert fake_st.warnings == []
    assert fake_st.successes == ["预算达标"]
    assert fake_st.infos == []
    assert len(fake_st.dataframes) == 1


@pytest.mark.parametrize(
    ("profiles", "rebalance_builder", "budget_builder", "configuration", "expected_message"),
    [
        ({"均衡型": {}}, lambda *_args: {}, lambda _profile: {}, lambda: None, "目标组合至少需要两个选项"),
        ({"保守型": {}, "均衡型": {}}, None, lambda _profile: {}, lambda: None, "再平衡计算器不可调用"),
        ({"保守型": {}, "均衡型": {}}, lambda *_args: {}, None, lambda: None, "风险预算计算器不可调用"),
        ({"保守型": {}, "均衡型": {}}, lambda *_args: {}, lambda _profile: {}, None, "风险配置 handler 不可调用"),
    ],
)
def test_rebalance_risk_renderer_rejects_invalid_contract_before_ui(
    monkeypatch,
    profiles,
    rebalance_builder,
    budget_builder,
    configuration,
    expected_message,
):
    """再平衡渲染契约不完整时，应在产生 UI 副作用前阻断。"""
    # Arrange
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    # Act / Assert
    with pytest.raises((TypeError, ValueError), match=expected_message):
        portfolio_facts.render_rebalance_risk_facts(
            profiles,
            rebalance_builder,
            budget_builder,
            configuration,
        )
    assert fake_st.markdowns == []


def test_rebalance_failure_stops_budget_and_configuration(monkeypatch):
    """再平衡计算失败时，不应继续计算预算或打开配置编辑器。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    def fail_rebalance(_profile, _amount):
        calls.append("rebalance")
        raise RuntimeError("rebalance failed")

    # Act / Assert
    with pytest.raises(RuntimeError, match="rebalance failed"):
        portfolio_facts.render_rebalance_risk_facts(
            {"保守型": {}, "均衡型": {}},
            fail_rebalance,
            lambda _profile: calls.append("budget"),
            lambda: calls.append("configuration"),
        )
    assert calls == ["rebalance"]


def test_followup_renderer_calls_handlers_in_order_and_uses_selected_batches(monkeypatch):
    """后续事实区应按雷达、操作检查、执行清单顺序运行。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    fake_st.selectbox_values["分批执行"] = 4
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    def build_execution(batches):
        calls.append(("execution", batches))
        return {
            "summary": "执行 1 项",
            "items": [{
                "direction": "增加",
                "fund_name": "宽基基金",
                "fund_code": "000001",
                "amount": 4000.0,
                "batches": 4,
                "per_batch": 1000.0,
                "current_weight": 40.0,
                "projected_weight": 50.0,
            }],
            "notes": ["仅为算术拆分"],
        }

    # Act
    portfolio_facts.render_portfolio_followup_facts({
        "opportunity_radar": lambda: calls.append(("radar",)),
        "pre_action_checklist": lambda: calls.append(("pre_action",)),
        "execution_checklist": build_execution,
    })

    # Assert
    assert calls == [("radar",), ("pre_action",), ("execution", 4)]
    assert len(fake_st.dataframes) == 1
    assert fake_st.dataframes[0][0].to_dict("records") == [{
        "方向": "增加",
        "基金": "宽基基金 (000001)",
        "金额": "4,000",
        "分批": "4 批 × 1,000",
        "占比变化": "40.0% → 50.0%",
    }]
    assert fake_st.captions == [
        "执行 1 项",
        "• 仅为算术拆分",
        "再平衡清单是按目标比例做的算术拆分，不是 AI 买卖结论；是否执行请结合上方 AI。",
    ]


def test_followup_renderer_uses_default_three_batches_and_handles_empty_items(monkeypatch):
    """未改批次时应默认三批，空执行项不生成空表。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    # Act
    portfolio_facts.render_portfolio_followup_facts({
        "opportunity_radar": lambda: calls.append("radar"),
        "pre_action_checklist": lambda: calls.append("pre_action"),
        "execution_checklist": lambda batches: (
            calls.append(("execution", batches))
            or {"summary": "无需执行", "items": [], "notes": []}
        ),
    })

    # Assert
    assert calls == ["radar", "pre_action", ("execution", 3)]
    assert fake_st.dataframes == []
    assert fake_st.captions == [
        "无需执行",
        "再平衡清单是按目标比例做的算术拆分，不是 AI 买卖结论；是否执行请结合上方 AI。",
    ]


def test_followup_renderer_rejects_missing_handler_before_any_call(monkeypatch):
    """执行清单 handler 缺失时，不应先运行雷达或操作检查。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    # Act / Assert
    with pytest.raises(KeyError, match="页面编排缺少处理函数：execution_checklist"):
        portfolio_facts.render_portfolio_followup_facts({
            "opportunity_radar": lambda: calls.append("radar"),
            "pre_action_checklist": lambda: calls.append("pre_action"),
        })
    assert calls == []
    assert fake_st.markdowns == []


@pytest.mark.parametrize(
    ("result", "expected_message"),
    [
        (None, "执行清单计算结果必须是映射"),
        ({"summary": "invalid", "items": "invalid", "notes": []}, "执行清单 items 必须是序列"),
        ({"summary": "invalid", "items": [], "notes": "invalid"}, "执行清单 notes 必须是序列"),
    ],
)
def test_followup_renderer_rejects_invalid_execution_result(monkeypatch, result, expected_message):
    """执行清单结构非法时，应明确阻断错误财务展示。"""
    # Arrange
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    # Act / Assert
    with pytest.raises(TypeError, match=expected_message):
        portfolio_facts.render_portfolio_followup_facts({
            "opportunity_radar": lambda: None,
            "pre_action_checklist": lambda: None,
            "execution_checklist": lambda _batches: result,
        })
    assert fake_st.dataframes == []


def test_ai_analysis_strips_actions_without_mutating_source():
    """AI 输入应清空旧建议动作，同时不修改原分析。"""
    # Arrange
    analysis = _analysis()
    analysis["suggestions"] = [{
        "type": "warning",
        "title": "集中度",
        "detail": "单只偏高",
        "action": "减仓",
    }]

    # Act
    clean = portfolio_facts.build_ai_portfolio_analysis(analysis)

    # Assert
    assert clean["suggestions"] == [{
        "type": "warning",
        "title": "集中度",
        "detail": "单只偏高",
        "action": "",
    }]
    assert analysis["suggestions"][0]["action"] == "减仓"


def test_ai_renderer_does_not_call_remote_handler_before_click(monkeypatch):
    """用户未点击 AI 按钮时，不应加载配置或调用远程服务。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    # Act
    result = portfolio_facts.render_portfolio_ai_explanation(
        _analysis(),
        lambda _analysis_input: calls.append("ai"),
    )

    # Assert
    assert result is None
    assert calls == []
    assert fake_st.spinner_messages == []


def test_ai_renderer_sends_clean_facts_and_renders_success_columns(monkeypatch):
    """远程 AI 成功时，应发送无动作事实并渲染三栏结果。"""
    # Arrange
    inputs = []
    fake_st = _FakeStreamlit()
    fake_st.button_values["问 AI：我的组合结构有什么问题"] = True
    monkeypatch.setattr(portfolio_facts, "st", fake_st)
    analysis = _analysis()
    analysis["suggestions"] = [{"type": "info", "title": "观察", "detail": "仅事实", "action": "买入"}]
    ai_result = {
        "summary": "结构总体均衡",
        "provider": "OpenAI",
        "key_points": ["宽基为主"],
        "risk_warnings": ["关注集中度"],
        "next_steps": ["继续观察"],
    }

    def explain(clean_analysis):
        inputs.append(clean_analysis)
        return ai_result

    # Act
    result = portfolio_facts.render_portfolio_ai_explanation(analysis, explain)

    # Assert
    assert result is ai_result
    assert inputs[0]["suggestions"][0]["action"] == ""
    assert fake_st.spinner_messages == ["正在用远程 AI 解读组合结构..."]
    assert fake_st.infos == ["结构总体均衡"]
    assert "解读来源：OpenAI（远程 AI）" in fake_st.captions
    assert fake_st.writes == ["- 宽基为主", "- 关注集中度", "- 继续观察"]


def test_ai_renderer_shows_unavailable_reason_without_local_fallback(monkeypatch):
    """远程 AI 不可用时，应只显示失败原因，不渲染本地替代结论。"""
    # Arrange
    fake_st = _FakeStreamlit()
    fake_st.button_values["问 AI：我的组合结构有什么问题"] = True
    monkeypatch.setattr(portfolio_facts, "st", fake_st)
    ai_result = {"source": "ai_unavailable", "fallback_reason": "未配置密钥"}

    # Act
    result = portfolio_facts.render_portfolio_ai_explanation(_analysis(), lambda _input: ai_result)

    # Assert
    assert result is ai_result
    assert fake_st.warnings == ["AI 未启用或调用失败，不展示本地规则替代结论。 未配置密钥"]
    assert fake_st.infos == []
    assert fake_st.writes == []


@pytest.mark.parametrize(
    ("analysis", "handler", "expected_message"),
    [
        (None, lambda _input: {}, "AI 组合解读 analysis 必须是映射"),
        ({}, None, "AI 组合解读 handler 不可调用"),
    ],
)
def test_ai_renderer_rejects_invalid_contract_before_ui(
    monkeypatch,
    analysis,
    handler,
    expected_message,
):
    """AI 解读接线非法时，应在展示按钮前阻断。"""
    # Arrange
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    # Act / Assert
    with pytest.raises(TypeError, match=expected_message):
        portfolio_facts.render_portfolio_ai_explanation(analysis, handler)
    assert fake_st.markdowns == []


@pytest.mark.parametrize(
    ("ai_result", "expected_message"),
    [
        (None, "AI 组合解读结果必须是映射"),
        ({"key_points": "invalid", "risk_warnings": [], "next_steps": []}, "AI 组合解读 key_points 必须是序列"),
        ({"key_points": [], "risk_warnings": "invalid", "next_steps": []}, "AI 组合解读 risk_warnings 必须是序列"),
        ({"key_points": [], "risk_warnings": [], "next_steps": "invalid"}, "AI 组合解读 next_steps 必须是序列"),
    ],
)
def test_ai_renderer_rejects_invalid_remote_result(monkeypatch, ai_result, expected_message):
    """AI 返回结构非法时，应阻断而不是渲染不可信内容。"""
    # Arrange
    fake_st = _FakeStreamlit()
    fake_st.button_values["问 AI：我的组合结构有什么问题"] = True
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    # Act / Assert
    with pytest.raises(TypeError, match=expected_message):
        portfolio_facts.render_portfolio_ai_explanation(_analysis(), lambda _input: ai_result)
    assert fake_st.infos == []
    assert fake_st.writes == []


def test_ai_renderer_propagates_remote_exception(monkeypatch):
    """远程调用异常应向上抛出，不伪造本地 AI 结果。"""
    # Arrange
    fake_st = _FakeStreamlit()
    fake_st.button_values["问 AI：我的组合结构有什么问题"] = True
    monkeypatch.setattr(portfolio_facts, "st", fake_st)

    def fail_remote(_input):
        raise RuntimeError("remote failed")

    # Act / Assert
    with pytest.raises(RuntimeError, match="remote failed"):
        portfolio_facts.render_portfolio_ai_explanation(_analysis(), fail_remote)
    assert fake_st.warnings == []
    assert fake_st.infos == []


def test_allocation_chart_model_preserves_order_and_values():
    """资产配置图模型应保持计算器给出的顺序和值。"""
    # Arrange
    allocation = {"宽基": 60.0, "债券": 40.0}

    # Act
    model = portfolio_facts.build_allocation_chart_model(allocation)

    # Assert
    assert model == {"names": ["宽基", "债券"], "values": [60.0, 40.0]}
    assert allocation == {"宽基": 60.0, "债券": 40.0}


def test_allocation_chart_model_rejects_non_mapping():
    """资产配置结果不是映射时，应阻断而不是生成错位图表。"""
    # Arrange / Act / Assert
    with pytest.raises(TypeError, match="资产配置数据必须是映射"):
        portfolio_facts.build_allocation_chart_model([("宽基", 60.0)])


@pytest.mark.parametrize(
    ("total_profit", "expected_class", "expected_profit"),
    [(200.0, "positive", "+200 元"), (-200.0, "negative", "-200 元")],
)
def test_structure_html_escapes_category_and_keeps_china_market_colors(
    total_profit,
    expected_class,
    expected_profit,
):
    """组合结构应转义名称，并严格保持涨红跌绿类名。"""
    # Arrange
    analysis = _analysis(total_profit)

    # Act
    model = portfolio_facts.build_portfolio_structure_html(analysis)

    # Assert
    assert "宽基&lt;script&gt;" in model["category_cards_html"]
    assert "宽基<script>" not in model["category_cards_html"]
    assert f'portfolio-mini-value {expected_class}' in model["risk_cards_html"]
    assert expected_profit in model["risk_cards_html"]


def test_structure_html_rejects_missing_risk_data():
    """组合分析缺少风险事实时，应明确阻断不完整展示。"""
    # Arrange / Act / Assert
    with pytest.raises(ValueError, match="组合结构缺少 risk 数据"):
        portfolio_facts.build_portfolio_structure_html({"categories": {}})


def test_rebalance_rows_are_precise_and_do_not_mutate_source():
    """再平衡展示应精确格式化比例和金额，且不修改计算结果。"""
    # Arrange
    rows = [{
        "资产类别": "宽基",
        "当前占比": 45.04,
        "目标占比": 50.0,
        "偏离": -4.96,
        "建议金额": 1234.5,
        "建议动作": "补足",
    }]

    # Act
    result = portfolio_facts.build_rebalance_table_rows(rows)

    # Assert
    assert result == [{
        "资产类别": "宽基",
        "当前占比": "45.0%",
        "目标占比": "50.0%",
        "偏离": "-5.0%",
        "目标差额(元)": "+1,234",
        "算术方向": "补足",
    }]
    assert rows[0]["建议金额"] == 1234.5
    assert rows[0]["建议动作"] == "补足"


def test_risk_budget_rows_use_fact_status_labels():
    """风险预算表应只映射事实状态，不生成买卖结论。"""
    # Arrange
    categories = [{
        "category": "宽基",
        "status": "over",
        "status_label": "超出",
        "current_pct": 60.0,
        "target_pct": 50.0,
        "usage_pct": 120.0,
    }, {
        "category": "现金",
        "status": "custom",
        "current_pct": 10.0,
        "target_pct": 10.0,
        "usage_pct": 100.0,
    }]

    # Act
    rows = portfolio_facts.build_risk_budget_table_rows(categories)

    # Assert
    assert rows == [{
        "资产类别": "宽基",
        "状态": "🔴 超配",
        "当前占比": "60.0%",
        "目标占比": "50.0%",
        "预算用量": "120%",
    }, {
        "资产类别": "现金",
        "状态": "custom",
        "当前占比": "10.0%",
        "目标占比": "10.0%",
        "预算用量": "100%",
    }]


def test_execution_rows_keep_code_optional_and_amount_arithmetic():
    """执行清单应保留纯算术金额，缺少代码时不拼接空括号。"""
    # Arrange
    items = [{
        "direction": "减少",
        "fund_name": "宽基基金",
        "fund_code": "",
        "amount": 2500.0,
        "batches": 2,
        "per_batch": 1250.0,
        "current_weight": 60.0,
        "projected_weight": 50.0,
    }]

    # Act
    rows = portfolio_facts.build_execution_checklist_rows(items)

    # Assert
    assert rows == [{
        "方向": "减少",
        "基金": "宽基基金",
        "金额": "2,500",
        "分批": "2 批 × 1,250",
        "占比变化": "60.0% → 50.0%",
    }]


def test_disabled_local_facts_does_not_require_or_call_content():
    """本地事实关闭时，不应加载内容 handler 或产生配置区副作用。"""
    # Arrange
    checked_modules = []

    def module_enabled(module_id):
        checked_modules.append(module_id)
        return False

    # Act
    portfolio_facts.render_portfolio_facts_workspace({}, module_enabled)

    # Assert
    assert checked_modules == ["portfolio_local"]


def test_enabled_local_facts_renders_container_and_calls_handlers_in_order(monkeypatch):
    """本地事实开启时，应渲染外层容器并按边界顺序调用 handler。"""
    # Arrange
    calls = []
    headers = []
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)
    monkeypatch.setattr(
        portfolio_facts,
        "render_section_header",
        lambda title, subtitle, eyebrow: headers.append((title, subtitle, eyebrow)),
    )

    def render_content(configuration):
        calls.append("content_before")
        configuration()
        calls.append("content_after")

    handlers = {
        "conflict_banner": lambda: calls.append("conflict_banner"),
        "capital_allocation": lambda: calls.append("capital_allocation"),
        "content": render_content,
        "configuration": lambda: calls.append("configuration"),
    }

    # Act
    portfolio_facts.render_portfolio_facts_workspace(handlers, lambda _module_id: True)

    # Assert
    assert calls == [
        "conflict_banner",
        "capital_allocation",
        "content_before",
        "configuration",
        "content_after",
    ]
    assert headers[0][0] == "本地事实材料（默认折叠）"
    assert fake_st.expanders == [(
        "本地事实：资金配置算术 / 结构占比 / 再平衡 / 纪律线 / 预算（非买卖结论）",
        {"expanded": False},
    )]
    assert "portfolio_rules_expander_open" not in fake_st.session_state


def test_enabled_local_facts_rejects_missing_handler_before_any_call(monkeypatch):
    """任一分层 handler 缺失时，应在产生局部页面副作用前阻断。"""
    # Arrange
    calls = []
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(portfolio_facts, "st", fake_st)
    handlers = {
        "conflict_banner": lambda: calls.append("conflict_banner"),
        "capital_allocation": lambda: calls.append("capital_allocation"),
        "content": lambda _configuration: calls.append("content"),
    }

    # Act
    def render_without_configuration():
        return portfolio_facts.render_portfolio_facts_workspace(handlers, lambda _module_id: True)

    # Assert
    with pytest.raises(KeyError, match="页面编排缺少处理函数：configuration"):
        render_without_configuration()
    assert calls == []
    assert fake_st.expanders == []


def test_enabled_local_facts_rejects_missing_content_handler():
    """外层依赖完整但缺少内容 handler 时，应明确指出接线错误。"""
    # Arrange
    handlers = {
        "conflict_banner": lambda: None,
        "capital_allocation": lambda: None,
        "configuration": lambda: None,
    }

    # Act
    def render_without_content():
        return portfolio_facts.render_portfolio_facts_workspace(handlers, lambda _module_id: True)

    # Assert
    with pytest.raises(KeyError, match="页面编排缺少处理函数：content"):
        render_without_content()


def test_enabled_local_facts_rejects_non_callable_handler_before_any_call():
    """任一分层 handler 不可调用时，应在只读前段执行前阻断。"""
    # Arrange
    calls = []
    handlers = {
        "conflict_banner": lambda: calls.append("conflict_banner"),
        "capital_allocation": lambda: calls.append("capital_allocation"),
        "content": lambda _configuration: calls.append("content"),
        "configuration": "invalid",
    }

    # Act
    def render_invalid_configuration():
        return portfolio_facts.render_portfolio_facts_workspace(
            handlers,
            lambda _module_id: True,
        )

    # Assert
    with pytest.raises(TypeError, match="页面编排处理函数不可调用：configuration"):
        render_invalid_configuration()
    assert calls == []
