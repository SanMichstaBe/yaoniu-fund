"""One-shot feedback messages that survive a Streamlit rerun."""

from collections.abc import Mapping

import streamlit as st

_FLASH_STATE_KEY = "_yaoniu_fund_queued_flash"
_FLASH_RENDERERS = {
    "success": "success",
    "info": "info",
    "warning": "warning",
    "error": "error",
}


def queue_flash(level: str, message: str) -> None:
    """Store one validated message for the next render pass."""
    if not isinstance(level, str) or level not in _FLASH_RENDERERS:
        allowed = ", ".join(_FLASH_RENDERERS)
        raise ValueError(f"Unsupported flash level {level!r}; expected one of: {allowed}")
    if not isinstance(message, str) or not message.strip():
        raise ValueError("Flash message must be a non-empty string")

    st.session_state[_FLASH_STATE_KEY] = {"level": level, "message": message}


def render_queued_flash() -> bool:
    """Consume and render a queued message once, discarding malformed state."""
    payload = st.session_state.pop(_FLASH_STATE_KEY, None)
    if not _is_valid_payload(payload):
        return False

    renderer = getattr(st, _FLASH_RENDERERS[payload["level"]])
    renderer(payload["message"])
    return True


def _is_valid_payload(payload: object) -> bool:
    """Validate session data before it can select a Streamlit renderer."""
    if not isinstance(payload, Mapping) or set(payload) != {"level", "message"}:
        return False

    level = payload["level"]
    message = payload["message"]
    return (
        isinstance(level, str)
        and level in _FLASH_RENDERERS
        and isinstance(message, str)
        and bool(message.strip())
    )


__all__ = ["queue_flash", "render_queued_flash"]
