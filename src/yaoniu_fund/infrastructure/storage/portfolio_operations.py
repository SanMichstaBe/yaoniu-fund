"""Destructive portfolio replacement and clear operations with compensation."""

import copy
import os

from .json_store import load_json_file, save_json_file
from .portfolio_repository import validate_portfolio_data
from .portfolio_state import portfolio_state_for


class PortfolioOperationError(RuntimeError):
    """A destructive portfolio operation failed or could not fully compensate."""

    def __init__(self, message, *, state_uncertain=False, original=None):
        self.state_uncertain = bool(state_uncertain)
        self.original = original
        super().__init__(str(message))


def replace_portfolio_data(config_file, portfolio, *, save_func=save_json_file):
    """Atomically persist validated data and refresh every live manager for the path."""
    validated = validate_portfolio_data(portfolio, config_file)
    payload = copy.deepcopy(validated)
    state = portfolio_state_for(config_file)
    with state.transaction():
        save_func(config_file, payload)
        state.portfolio = payload


def clear_portfolio_data(config_file, *, save_func=save_json_file):
    """Back up and clear one portfolio, compensating any failed main-ledger write."""
    state = portfolio_state_for(config_file)
    with state.transaction():
        before = validate_portfolio_data(
            load_json_file(config_file, [], strict=True),
            config_file,
        )
        before = copy.deepcopy(before)
        backup_path = os.fspath(config_file) + ".backup.json"

        save_func(backup_path, before)
        try:
            save_func(config_file, [])
        except Exception as exc:
            try:
                save_func(config_file, before)
            except Exception as rollback_exc:
                _refresh_state_from_disk(state, config_file)
                raise PortfolioOperationError(
                    "清空持仓失败且自动回滚不完整，账本状态需要人工核对："
                    + str(rollback_exc)[:160],
                    state_uncertain=True,
                    original=exc,
                ) from exc

            state.portfolio = before
            raise PortfolioOperationError(
                "清空持仓失败，已恢复原账本：" + str(exc)[:160],
                original=exc,
            ) from exc

        state.portfolio = []
        return len(before)


def _refresh_state_from_disk(state, config_file):
    try:
        current = load_json_file(config_file, [], strict=True)
        state.portfolio = validate_portfolio_data(current, config_file)
    except Exception:
        pass
