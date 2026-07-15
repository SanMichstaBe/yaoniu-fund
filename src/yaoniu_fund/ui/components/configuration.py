"""Shared feedback rendering for persisted configuration changes."""

from collections.abc import Mapping
from typing import Any

import streamlit as st


def render_configuration_save_result(
    result: Mapping[str, Any],
    *,
    success_message: str,
) -> bool:
    """Show success and rerun only after the application boundary confirms save."""
    if isinstance(result, Mapping) and result.get("ok") is True:
        st.success(success_message)
        st.rerun()
        return True

    message = result.get("message") if isinstance(result, Mapping) else None
    st.error(str(message or "配置保存失败，请稍后重试。"))
    return False
