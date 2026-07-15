"""Stable project and runtime-data paths.

Simple JSON filenames are always stored under ``DATA_DIR`` so launching the
application from another working directory cannot create a second ledger.
Explicit absolute paths and relative paths with a directory component remain
available for tests and integrations.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
DATA_DIR_OVERRIDE = str(os.environ.get("YAONIU_DATA_DIR") or "").strip()
DATA_DIR = Path(DATA_DIR_OVERRIDE or (PROJECT_ROOT / "data")).expanduser().resolve()


def resolve_data_path(path):
    """Resolve a runtime path without changing explicit test/integration paths."""
    value = Path(os.fspath(path)).expanduser()
    if value.is_absolute():
        return value.resolve()
    if value.parent != Path("."):
        return (Path.cwd() / value).resolve()
    return DATA_DIR / value.name


def resolve_data_dir(base_dir=None):
    """Resolve the default runtime directory while preserving explicit roots."""
    if base_dir in (None, "", "."):
        return DATA_DIR
    value = Path(os.fspath(base_dir)).expanduser().resolve()
    if value == PROJECT_ROOT:
        return DATA_DIR
    return value


def migrate_legacy_data_file(path):
    """Move a legacy root-level JSON file into DATA_DIR once, if needed."""
    if DATA_DIR_OVERRIDE:
        return
    value = Path(os.fspath(path)).expanduser()
    if value.is_absolute() or value.parent != Path("."):
        return
    source = PROJECT_ROOT / value.name
    target = DATA_DIR / value.name
    if target.exists() or not source.is_file() or source.is_symlink():
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        source.replace(target)
    except FileNotFoundError:
        pass
