"""Validated JSON repository for portfolio and pending-order ledgers."""

import os

from yaoniu_fund.domain.portfolio_validation import (
    PortfolioValidationError,
    normalize_pending_orders,
    normalize_portfolio_data,
)

from .json_store import DataFileError, load_json_file, save_json_file


def validate_portfolio_data(portfolio, path="portfolio.json"):
    """Translate pure portfolio validation failures into storage-safe errors."""
    try:
        return normalize_portfolio_data(portfolio)
    except PortfolioValidationError as exc:
        raise DataFileError(path, str(exc), exc) from exc


def validate_pending_orders(data, path="pending_orders.json"):
    """Translate pure pending-order validation failures into storage-safe errors."""
    try:
        return normalize_pending_orders(data)
    except PortfolioValidationError as exc:
        raise DataFileError(path, str(exc), exc) from exc


class PortfolioRepository:
    """Persist validated portfolio state without owning business transactions or locks."""

    def __init__(
        self,
        config_file,
        pending_file,
        *,
        portfolio_validator=None,
        pending_validator=None,
    ):
        self.config_file = os.fspath(config_file)
        self.pending_file = os.fspath(pending_file)
        self._portfolio_validator = portfolio_validator or validate_portfolio_data
        self._pending_validator = pending_validator or validate_pending_orders

    def load_portfolio(self):
        data = load_json_file(self.config_file, [], strict=True)
        return self._portfolio_validator(data, self.config_file)

    def save_portfolio(self, portfolio):
        validated = self._portfolio_validator(portfolio, self.config_file)
        save_json_file(self.config_file, validated)
        return validated

    def load_pending_orders(self):
        data = load_json_file(self.pending_file, [], strict=True)
        return self._pending_validator(data, self.pending_file)

    def save_pending_orders(self, pending_orders):
        validated = self._pending_validator(pending_orders, self.pending_file)
        save_json_file(self.pending_file, validated)
        return validated
