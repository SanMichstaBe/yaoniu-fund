"""Shared handler contracts for Streamlit page orchestration."""

from collections.abc import Callable, Mapping
from typing import Any

WorkspaceHandler = Callable[..., Any]


def require_handler(handlers: Mapping[str, WorkspaceHandler], key: str) -> WorkspaceHandler:
    """Return a callable handler or fail fast with the missing contract key."""
    try:
        handler = handlers[key]
    except KeyError:
        raise KeyError(f"页面编排缺少处理函数：{key}") from None
    if not callable(handler):
        raise TypeError(f"页面编排处理函数不可调用：{key}")
    return handler
