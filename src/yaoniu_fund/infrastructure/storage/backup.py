"""
Local backup / restore helpers.

Backups are zip files with a manifest plus whitelisted JSON files under data/.
Sensitive credentials are always excluded from newly created backups. Legacy
backups may restore credentials only when explicitly allowed by the caller.
"""

import csv
import io
import json
import os
import subprocess
import tempfile
import zipfile
from contextlib import nullcontext
from datetime import datetime

from .json_store import load_json_file, save_json_file
from .paths import resolve_data_dir
from .portfolio_operations import replace_portfolio_data
from .portfolio_repository import validate_pending_orders, validate_portfolio_data
from .portfolio_state import portfolio_transaction_lock

BACKUP_VERSION = 1
APP_NAME = "yaoniu-fund"

MODE_CONFIG = "config"
MODE_FULL = "full"

CONFIG_FILES = [
    "ai_config.json",
    "email_config.json",
    "alert_rules.json",
    "risk_budget.json",
    "sell_discipline.json",
    "ui_prefs.json",
]

PERSONAL_DATA_FILES = [
    "portfolio.json",
    "pending_orders.json",
    "valuation_history.json",
    "analysis_history.json",
    "notifications.json",
    "ai_decision_plans.json",
    "decision_action_history.json",
    "review_workflow_history.json",
    "portfolio_snapshot_history.json",
    "news_fetch_status.json",
    "news_attribution_cache.json",
    "fund_flow_cache.json",
    "review_question_resolved.json",
    "email_send_state.json",
]

ALLOWED_FILES = CONFIG_FILES + PERSONAL_DATA_FILES
SENSITIVE_FIELDS = {
    "ai_config.json": ["openai_api_key", "deepseek_api_key", "mimo_api_key", "custom_api_key"],
    "email_config.json": ["password"],
}


def create_backup_bytes(mode=MODE_CONFIG, include_sensitive=False, base_dir="."):
    """Return a redacted zip backup as bytes.

    ``include_sensitive`` remains only for backward call compatibility. Export
    is fail-closed and never writes API keys or mail authorization codes.
    """
    del include_sensitive
    mode = mode if mode in [MODE_CONFIG, MODE_FULL] else MODE_CONFIG
    base_dir = os.fspath(resolve_data_dir(base_dir))
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    files = _files_for_mode(mode)
    manifest_files = []
    buffer = io.BytesIO()

    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for filename in files:
            path = os.path.join(base_dir, filename)
            if not os.path.isfile(path):
                continue
            data = load_json_file(path, None, strict=True)
            if data is None:
                continue
            clean_data, removed = _sanitize_file_data(filename, data)
            zf.writestr("data/" + filename, json.dumps(clean_data, ensure_ascii=False, indent=2))
            manifest_files.append({
                "name": filename,
                "sensitive_fields_removed": removed,
            })

        manifest = {
            "app": APP_NAME,
            "backup_version": BACKUP_VERSION,
            "mode": mode,
            "created_at": now,
            "include_sensitive": False,
            "files": manifest_files,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    return buffer.getvalue()


def backup_filename(mode=MODE_CONFIG):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = "full" if mode == MODE_FULL else "config"
    return f"yaoniu-{suffix}-backup-{stamp}.zip"


def inspect_backup(zip_bytes):
    manifest, _ = _read_backup(zip_bytes)
    return manifest


def restore_backup(zip_bytes, restore_mode=None, include_sensitive=False, base_dir=".", backup_current=True):
    """Restore whitelisted files from a backup.

    Returns a summary dict. Existing sensitive fields are preserved unless
    include_sensitive is true and the backup contains those fields.
    """
    base_dir = os.fspath(resolve_data_dir(base_dir))
    manifest, entries = _read_backup(zip_bytes)
    backup_mode = manifest.get("mode", MODE_CONFIG)
    restore_mode = restore_mode if restore_mode in [MODE_CONFIG, MODE_FULL] else backup_mode
    allowed = set(_files_for_mode(restore_mode))
    restored = []
    skipped = []
    portfolio_path = os.path.join(base_dir, "portfolio.json")
    transaction = nullcontext()
    if "portfolio.json" in entries and "portfolio.json" in allowed:
        transaction = portfolio_transaction_lock(portfolio_path)

    with transaction:
        pre_restore_path = _restore_entries(
            entries,
            allowed,
            base_dir,
            include_sensitive,
            backup_current,
            restored,
            skipped,
        )

    return {
        "mode": restore_mode,
        "source_mode": backup_mode,
        "restored": restored,
        "skipped": skipped,
        "pre_restore_path": pre_restore_path,
    }


def _restore_entries(
        entries, allowed, base_dir, include_sensitive, backup_current, restored, skipped):
    """Restore entries while the caller holds any required portfolio transaction lock."""
    pre_restore_path = ""
    if backup_current:
        backup_dir = os.path.join(base_dir, "local_backups")
        os.makedirs(backup_dir, mode=0o700, exist_ok=True)
        _apply_private_permissions(backup_dir, is_directory=True)
        pre_restore_path = os.path.join(
            backup_dir,
            "pre_restore_" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".zip",
        )
        backup_bytes = create_backup_bytes(MODE_FULL, include_sensitive=False, base_dir=base_dir)
        _write_private_backup(pre_restore_path, backup_bytes)

    operations = []
    for filename, data in entries.items():
        if filename not in allowed:
            skipped.append(filename)
            continue
        next_data = _merge_sensitive_fields(filename, data, base_dir, include_sensitive)
        target_path = os.path.join(base_dir, filename)
        next_data = _validate_restore_payload(filename, next_data, target_path)
        operations.append((filename, target_path, next_data))

    snapshots = {
        target_path: _snapshot_file(target_path)
        for _, target_path, _ in operations
    }
    completed = []
    try:
        for filename, target_path, next_data in operations:
            _write_restored_file(filename, target_path, next_data)
            completed.append((filename, target_path))
    except Exception as exc:
        rollback_errors = []
        for filename, target_path in reversed(completed):
            try:
                _restore_file_snapshot(target_path, snapshots[target_path])
                if filename == "portfolio.json":
                    _refresh_portfolio_state_from_snapshot(target_path, snapshots[target_path])
            except Exception as rollback_exc:
                rollback_errors.append(f"{filename}: {rollback_exc}")
        if rollback_errors:
            raise RuntimeError(
                "恢复失败且自动回滚不完整：" + "; ".join(rollback_errors)
            ) from exc
        raise RuntimeError("恢复失败，已自动回滚全部已修改文件：" + str(exc)) from exc

    restored.extend(filename for filename, _, _ in operations)
    return pre_restore_path


def _validate_restore_payload(filename, data, target_path):
    try:
        json.dumps(data, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("备份中的 " + filename + " 包含不可写入的数据") from exc
    if filename == "portfolio.json":
        return validate_portfolio_data(data, target_path)
    if filename == "pending_orders.json":
        return validate_pending_orders(data, target_path)
    if filename == "ai_config.json" and not isinstance(data, dict):
        raise ValueError("备份中的 AI 配置结构无效")
    return data


def _write_restored_file(filename, target_path, data):
    if filename == "portfolio.json":
        replace_portfolio_data(target_path, data)
        return
    save_json_file(target_path, data)


def _snapshot_file(path):
    if not os.path.exists(path):
        return {"exists": False, "bytes": b""}
    with open(path, "rb") as file:
        return {"exists": True, "bytes": file.read()}


def _restore_file_snapshot(path, snapshot):
    if not snapshot["exists"]:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".restore-rollback-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(snapshot["bytes"])
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, path)
        _fsync_directory(directory)
    except Exception:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise


def _refresh_portfolio_state_from_snapshot(path, snapshot):
    if not snapshot["exists"]:
        replace_portfolio_data(path, [])
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    data = json.loads(snapshot["bytes"].decode("utf-8-sig"))
    replace_portfolio_data(path, data)


def backup_summary(manifest):
    files = manifest.get("files", []) if isinstance(manifest, dict) else []
    removed = []
    for item in files:
        for field in item.get("sensitive_fields_removed", []) or []:
            removed.append(item.get("name", "") + ":" + field)
    return {
        "mode": manifest.get("mode", ""),
        "created_at": manifest.get("created_at", ""),
        "file_count": len(files),
        "include_sensitive": bool(manifest.get("include_sensitive")),
        "removed_sensitive_count": len(removed),
    }


def _files_for_mode(mode):
    if mode == MODE_FULL:
        return list(ALLOWED_FILES)
    return list(CONFIG_FILES)


def _sanitize_file_data(filename, data):
    if not isinstance(data, dict):
        return data, []
    result = dict(data)
    removed = []
    for field in SENSITIVE_FIELDS.get(filename, []):
        if result.get(field):
            result[field] = ""
            removed.append(field)
    return result, removed


def _merge_sensitive_fields(filename, incoming, base_dir, include_sensitive):
    if include_sensitive or not isinstance(incoming, dict):
        return incoming
    fields = SENSITIVE_FIELDS.get(filename, [])
    if not fields:
        return incoming
    existing = load_json_file(os.path.join(base_dir, filename), {}, strict=True)
    if not isinstance(existing, dict):
        existing = {}
    result = dict(incoming)
    for field in fields:
        if existing.get(field):
            result[field] = existing.get(field)
    return result


def _write_private_backup(path, payload):
    """Atomically write a backup file with owner-only permissions."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, mode=0o700, exist_ok=True)
    _apply_private_permissions(directory, is_directory=True)
    fd, temp_path = tempfile.mkstemp(prefix=".pre-restore-", suffix=".tmp", dir=directory)
    try:
        if os.name == "nt":
            _apply_private_permissions(temp_path, is_directory=False)
        elif hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        else:
            os.chmod(temp_path, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, path)
        _apply_private_permissions(path, is_directory=False)
        _fsync_directory(directory)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise


def _apply_private_permissions(path, is_directory=False):
    """Restrict a backup path to the current user on POSIX and Windows."""
    if os.name != "nt":
        os.chmod(path, 0o700 if is_directory else 0o600)
        return

    command = _windows_private_acl_command(
        path,
        is_directory=is_directory,
        principal=_current_windows_user_sid(),
        executable=_windows_system_executable("icacls.exe"),
    )
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, check=False, timeout=10,
        )
    except subprocess.TimeoutExpired as exc:
        raise OSError("限制备份文件权限超时") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise OSError("无法限制备份文件权限" + (("：" + detail[:160]) if detail else ""))


def _current_windows_user_sid():
    """Resolve the authenticated process user SID without trusting USERNAME."""
    try:
        completed = subprocess.run(
            [_windows_system_executable("whoami.exe"), "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except subprocess.TimeoutExpired as exc:
        raise OSError("识别当前 Windows 用户 SID 超时") from exc
    if completed.returncode == 0:
        for row in csv.reader((completed.stdout or "").splitlines()):
            for value in row:
                sid = str(value or "").strip()
                if sid.upper().startswith("S-1-"):
                    return "*" + sid
    detail = (completed.stderr or completed.stdout or "").strip()
    raise OSError("无法识别当前 Windows 用户 SID" + (("：" + detail[:160]) if detail else ""))


def _windows_system_executable(filename):
    """Resolve a trusted executable from the real Windows system directory."""
    import ctypes

    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    if length <= 0 or length >= len(buffer):
        raise OSError("无法定位 Windows System32 目录")
    executable = os.path.join(buffer.value, filename)
    if not os.path.isfile(executable):
        raise OSError("缺少 Windows 系统命令：" + filename)
    return executable


def _windows_private_acl_command(path, is_directory, principal, executable="icacls"):
    """Build an icacls command without shell interpolation."""
    rights = "(OI)(CI)F" if is_directory else "F"
    return [
        executable,
        os.path.abspath(path),
        "/inheritance:r",
        "/grant:r",
        str(principal) + ":" + rights,
        "/grant:r",
        "*S-1-5-18:" + rights,
    ]


def _fsync_directory(directory):
    """Best-effort directory sync after an atomic replace."""
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    try:
        directory_fd = os.open(directory, flags)
    except OSError:
        return
    try:
        os.fsync(directory_fd)
    except OSError:
        pass
    finally:
        os.close(directory_fd)


def _read_backup(zip_bytes):
    if not zip_bytes:
        raise ValueError("备份文件为空。")
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("备份文件不是有效的 zip。") from exc

    with zf:
        names = zf.namelist()
        for name in names:
            _validate_zip_name(name)
        if "manifest.json" not in names:
            raise ValueError("备份缺少 manifest.json。")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        if manifest.get("app") != APP_NAME:
            raise ValueError("备份来源不是要牛基金。")
        if int(manifest.get("backup_version", 0) or 0) > BACKUP_VERSION:
            raise ValueError("备份版本较新，当前程序无法恢复。")

        entries = {}
        manifest_names = {
            item.get("name")
            for item in manifest.get("files", [])
            if isinstance(item, dict)
        }
        for name in names:
            if not name.startswith("data/") or name == "data/":
                continue
            filename = name[len("data/"):]
            if filename not in manifest_names:
                raise ValueError("备份包含未登记文件：" + filename)
            if filename not in ALLOWED_FILES:
                raise ValueError("备份包含不允许恢复的文件：" + filename)
            entries[filename] = json.loads(zf.read(name).decode("utf-8-sig"))
    return manifest, entries


def _validate_zip_name(name):
    normalized = name.replace("\\", "/")
    parts = normalized.split("/")
    if normalized.startswith("/") or ".." in parts:
        raise ValueError("备份包含不安全路径：" + name)
    if name != normalized:
        raise ValueError("备份包含不安全路径：" + name)
