"""纪律配置应用边界测试。"""

from yaoniu_fund.application.discipline_configuration_service import (
    load_risk_budget_configuration,
    load_sell_discipline_configuration,
    save_risk_budget_configuration,
    save_sell_discipline_configuration,
)


class FakeRiskBudgetManager:
    def __init__(self, *, saved=None):
        self.saved = saved
        self.calls = []

    def single_fund_cap(self):
        return 25

    def category_caps(self):
        return {"A股宽基": 45}

    def theme_caps(self):
        return {"科技": 30}

    def save_config(self, **kwargs):
        self.calls.append(kwargs)
        return self.saved if self.saved is not None else kwargs


class FakeSellDisciplineConfig:
    def __init__(self, *, saved=None):
        self.saved = saved
        self.calls = []

    def take_profit_pct(self):
        return 30

    def stop_loss_pct(self):
        return -15

    def drawdown_pp(self):
        return 10

    def save_config(self, **kwargs):
        self.calls.append(kwargs)
        return self.saved if self.saved is not None else kwargs


def test_load_risk_budget_returns_precise_configuration_and_manager():
    """在配置合法时，读取风险预算应返回精确值与同一只读实例。"""
    # Arrange
    manager = FakeRiskBudgetManager()

    # Act
    result = load_risk_budget_configuration(lambda: manager)

    # Assert
    assert result == {
        "ok": True,
        "configuration": {
            "single_fund_cap": 25.0,
            "category_caps": {"A股宽基": 45},
            "theme_caps": {"科技": 30},
        },
        "manager": manager,
    }


def test_load_risk_budget_rejects_invalid_mapping_structure():
    """在分类上限不是映射时，读取风险预算应返回稳定错误且不泄漏异常。"""
    # Arrange
    manager = FakeRiskBudgetManager()
    manager.category_caps = lambda: [45]

    # Act
    result = load_risk_budget_configuration(lambda: manager)

    # Assert
    assert result == {
        "ok": False,
        "error_code": "risk_budget_load_failed",
        "message": "风险预算读取失败，请检查本地配置文件。",
    }


def test_load_sell_discipline_returns_precise_configuration_and_config():
    """在配置合法时，读取纪律线应返回精确值与同一只读实例。"""
    # Arrange
    config = FakeSellDisciplineConfig()

    # Act
    result = load_sell_discipline_configuration(lambda: config)

    # Assert
    assert result == {
        "ok": True,
        "configuration": {
            "take_profit_pct": 30.0,
            "stop_loss_pct": -15.0,
            "drawdown_pp": 10.0,
        },
        "config": config,
    }


def test_load_sell_discipline_contains_factory_failure():
    """在配置实例创建失败时，读取纪律线应返回稳定错误。"""
    # Arrange
    def failing_factory():
        raise OSError("disk unavailable")

    # Act
    result = load_sell_discipline_configuration(failing_factory)

    # Assert
    assert result == {
        "ok": False,
        "error_code": "sell_discipline_load_failed",
        "message": "纪律线读取失败，请检查本地配置文件。",
    }


def test_save_risk_budget_forwards_exact_values_to_isolated_manager():
    """在保存风险预算时，应向独立实例精确传递全部控件值。"""
    # Arrange
    manager = FakeRiskBudgetManager()

    # Act
    result = save_risk_budget_configuration(
        single_fund_cap=28.0,
        category_caps={"A股宽基": 42.0},
        theme_caps={"科技": 26.0},
        manager_factory=lambda: manager,
    )

    # Assert
    assert result["ok"] is True
    assert manager.calls == [{
        "single_fund_cap": 28.0,
        "category_caps": {"A股宽基": 42.0},
        "theme_caps": {"科技": 26.0},
    }]


def test_save_risk_budget_rejects_invalid_result_structure():
    """在底层返回非映射时，保存风险预算应视为失败。"""
    # Arrange
    manager = FakeRiskBudgetManager(saved=[])

    # Act
    result = save_risk_budget_configuration(
        single_fund_cap=25,
        category_caps={},
        theme_caps={},
        manager_factory=lambda: manager,
    )

    # Assert
    assert result == {
        "ok": False,
        "error_code": "risk_budget_save_failed",
        "message": "风险预算保存失败，原配置未确认变更。",
    }


def test_save_risk_budget_contains_storage_failure():
    """在底层写入失败时，保存风险预算应返回失败且不泄漏异常。"""
    # Arrange
    class FailingManager(FakeRiskBudgetManager):
        def save_config(self, **kwargs):
            raise OSError("read only")

    # Act
    result = save_risk_budget_configuration(
        single_fund_cap=25,
        category_caps={},
        theme_caps={},
        manager_factory=FailingManager,
    )

    # Assert
    assert result == {
        "ok": False,
        "error_code": "risk_budget_save_failed",
        "message": "风险预算保存失败，原配置未确认变更。",
    }


def test_save_sell_discipline_forwards_exact_values_to_isolated_config():
    """在保存纪律线时，应向独立实例精确传递全部控件值。"""
    # Arrange
    config = FakeSellDisciplineConfig()

    # Act
    result = save_sell_discipline_configuration(
        take_profit_pct=35.0,
        stop_loss_pct=-12.0,
        drawdown_pp=8.0,
        config_factory=lambda: config,
    )

    # Assert
    assert result["ok"] is True
    assert config.calls == [{
        "take_profit_pct": 35.0,
        "stop_loss_pct": -12.0,
        "drawdown_pp": 8.0,
    }]


def test_save_sell_discipline_contains_storage_failure():
    """在底层写入失败时，保存纪律线应返回失败且不伪报成功。"""
    # Arrange
    class FailingConfig(FakeSellDisciplineConfig):
        def save_config(self, **kwargs):
            raise OSError("read only")

    # Act
    result = save_sell_discipline_configuration(
        take_profit_pct=30,
        stop_loss_pct=-15,
        drawdown_pp=10,
        config_factory=FailingConfig,
    )

    # Assert
    assert result == {
        "ok": False,
        "error_code": "sell_discipline_save_failed",
        "message": "纪律线保存失败，原配置未确认变更。",
    }


def test_save_sell_discipline_rejects_invalid_result_structure():
    """在底层返回非映射时，保存纪律线应视为失败。"""
    # Arrange
    config = FakeSellDisciplineConfig(saved=[])

    # Act
    result = save_sell_discipline_configuration(
        take_profit_pct=30,
        stop_loss_pct=-15,
        drawdown_pp=10,
        config_factory=lambda: config,
    )

    # Assert
    assert result == {
        "ok": False,
        "error_code": "sell_discipline_save_failed",
        "message": "纪律线保存失败，原配置未确认变更。",
    }
