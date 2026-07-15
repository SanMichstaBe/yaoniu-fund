"""Application boundary for loading and saving discipline configuration."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from yaoniu_fund.domain.risk_budget import RiskBudgetManager
from yaoniu_fund.domain.sell_discipline import SellDisciplineConfig


def load_risk_budget_configuration(
    manager_factory: Callable[[], Any] = RiskBudgetManager,
) -> dict[str, Any]:
    """Load a validated risk-budget view without exposing storage errors to UI."""
    try:
        manager = manager_factory()
        configuration = {
            "single_fund_cap": float(manager.single_fund_cap()),
            "category_caps": _mapping_copy(manager.category_caps(), "资产大类上限"),
            "theme_caps": _mapping_copy(manager.theme_caps(), "行业主题上限"),
        }
        return {"ok": True, "configuration": configuration, "manager": manager}
    except Exception:
        return _error("risk_budget_load_failed", "风险预算读取失败，请检查本地配置文件。")


def save_risk_budget_configuration(
    *,
    single_fund_cap: Any,
    category_caps: Mapping[str, Any],
    theme_caps: Mapping[str, Any],
    manager_factory: Callable[[], Any] = RiskBudgetManager,
) -> dict[str, Any]:
    """Persist risk-budget values through a fresh isolated manager instance."""
    try:
        normalized_categories = _mapping_copy(category_caps, "资产大类上限")
        normalized_themes = _mapping_copy(theme_caps, "行业主题上限")
        saved = manager_factory().save_config(
            single_fund_cap=single_fund_cap,
            category_caps=normalized_categories,
            theme_caps=normalized_themes,
        )
        if not isinstance(saved, Mapping):
            raise TypeError("风险预算保存结果必须是映射")
        return {"ok": True, "configuration": dict(saved)}
    except Exception:
        return _error("risk_budget_save_failed", "风险预算保存失败，原配置未确认变更。")


def load_sell_discipline_configuration(
    config_factory: Callable[[], Any] = SellDisciplineConfig,
) -> dict[str, Any]:
    """Load a validated sell-discipline view without exposing storage errors to UI."""
    try:
        config = config_factory()
        configuration = {
            "take_profit_pct": float(config.take_profit_pct()),
            "stop_loss_pct": float(config.stop_loss_pct()),
            "drawdown_pp": float(config.drawdown_pp()),
        }
        return {"ok": True, "configuration": configuration, "config": config}
    except Exception:
        return _error("sell_discipline_load_failed", "纪律线读取失败，请检查本地配置文件。")


def save_sell_discipline_configuration(
    *,
    take_profit_pct: Any,
    stop_loss_pct: Any,
    drawdown_pp: Any,
    config_factory: Callable[[], Any] = SellDisciplineConfig,
) -> dict[str, Any]:
    """Persist sell-discipline values through a fresh isolated config instance."""
    try:
        saved = config_factory().save_config(
            take_profit_pct=take_profit_pct,
            stop_loss_pct=stop_loss_pct,
            drawdown_pp=drawdown_pp,
        )
        if not isinstance(saved, Mapping):
            raise TypeError("纪律线保存结果必须是映射")
        return {"ok": True, "configuration": dict(saved)}
    except Exception:
        return _error("sell_discipline_save_failed", "纪律线保存失败，原配置未确认变更。")


def _mapping_copy(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(label + "必须是映射")
    return dict(value)


def _error(error_code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error_code": error_code, "message": message}
