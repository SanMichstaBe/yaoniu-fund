"""Canonical in-process portfolio state and cross-process transaction locks."""

import os
import threading
from contextlib import contextmanager

from .json_store import process_file_lock
from .paths import resolve_data_path

_PORTFOLIO_STATES = {}
_PORTFOLIO_STATES_GUARD = threading.Lock()


class PortfolioState:
    """Share one active portfolio view and lock for each resolved ledger path."""

    def __init__(self, path):
        self.path = os.fspath(resolve_data_path(path))
        self.lock = threading.RLock()
        self.portfolio = []

    @contextmanager
    def transaction(self):
        """Serialize a full read-modify-write transaction across threads and processes."""
        with self.lock:
            with process_file_lock(self.path):
                yield self


def portfolio_state_for(path):
    """Return the canonical state object for a resolved portfolio path."""
    key = os.fspath(resolve_data_path(path))
    with _PORTFOLIO_STATES_GUARD:
        state = _PORTFOLIO_STATES.get(key)
        if state is None:
            state = PortfolioState(key)
            _PORTFOLIO_STATES[key] = state
        return state


def portfolio_transaction_lock(path):
    """Return a transaction context for restore and replacement workflows."""
    return portfolio_state_for(path).transaction()
