"""Personal UI visibility prefs — what to show on the Streamlit front-end.

Solo-user product: tick modules you want; unticked stay hidden (code remains).
Persisted in ui_prefs.json next to other local data files.
"""

from __future__ import annotations

from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

UI_PREFS_PATH = "ui_prefs.json"

# id -> default visible. All five primary pages always remain available in nav.
UI_MODULE_DEFS = [
    # —— 今天 ——
    {"id": "console_guide", "label": "今天：流程教学条", "group": "今天", "default": False},
    {"id": "console_ledger", "label": "今天：账本快照", "group": "今天", "default": True},
    {"id": "console_extra", "label": "今天：复盘/健康/本地材料/市场详情", "group": "今天", "default": False},
    # —— 组合 ——
    {"id": "portfolio_guide", "label": "组合：流程教学条", "group": "组合", "default": False},
    {"id": "portfolio_local", "label": "组合：再平衡/纪律/预算等本地算术", "group": "组合", "default": False},
    # —— 研究 ——
    {"id": "research_compare", "label": "研究：基金对比", "group": "研究", "default": False},
    # —— 设置 ——
    {"id": "settings_email", "label": "设置：邮件", "group": "设置", "default": False},
    {"id": "settings_beginner", "label": "设置：新手指南", "group": "设置", "default": False},
    {"id": "settings_governance", "label": "设置：本地体检", "group": "设置", "default": True},
]

_DEFAULT_MAP = {m["id"]: bool(m["default"]) for m in UI_MODULE_DEFS}

# Presets
PRESET_DAILY = {m["id"]: bool(m["default"]) for m in UI_MODULE_DEFS}  # same as defaults
PRESET_ALL = {m["id"]: True for m in UI_MODULE_DEFS}


def default_modules():
    return dict(_DEFAULT_MAP)


def load_ui_prefs(path=UI_PREFS_PATH):
    raw = load_json_file(path, {})
    modules = default_modules()
    saved = raw.get("modules") if isinstance(raw, dict) else None
    if isinstance(saved, dict):
        for key, val in saved.items():
            if key in modules:
                modules[key] = bool(val)
    return {
        "modules": modules,
        "updated_at": (raw or {}).get("updated_at") if isinstance(raw, dict) else "",
    }


def save_ui_prefs(modules, path=UI_PREFS_PATH):
    from datetime import datetime

    clean = default_modules()
    for key, val in (modules or {}).items():
        if key in clean:
            clean[key] = bool(val)
    payload = {
        "modules": clean,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    save_json_file(path, payload)
    return payload


def apply_preset(name):
    name = str(name or "").strip().lower()
    if name in ("all", "全部", "full"):
        mods = dict(PRESET_ALL)
    else:
        mods = dict(PRESET_DAILY)
    save_ui_prefs(mods)
    return mods


def is_module_on(module_id, prefs=None):
    """Return whether a module should render. Unknown ids default True (safe)."""
    mid = str(module_id or "").strip()
    if not mid:
        return True
    if mid not in _DEFAULT_MAP:
        return True
    if prefs is None:
        prefs = load_ui_prefs()
    modules = prefs.get("modules") if isinstance(prefs, dict) else None
    if not isinstance(modules, dict):
        return _DEFAULT_MAP.get(mid, True)
    if mid not in modules:
        return _DEFAULT_MAP.get(mid, True)
    return bool(modules[mid])


def modules_by_group():
    groups = {}
    for item in UI_MODULE_DEFS:
        groups.setdefault(item["group"], []).append(item)
    return groups
