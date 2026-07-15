"""
Safe JSON file helpers for local user data.
"""

import copy
import json
import math
import os
import shutil
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime

from .paths import migrate_legacy_data_file, resolve_data_path

_PROCESS_LOCK_STATE = threading.local()
_THREAD_FILE_LOCKS = {}
_THREAD_FILE_LOCKS_GUARD = threading.Lock()


def _thread_file_lock(path):
    with _THREAD_FILE_LOCKS_GUARD:
        lock = _THREAD_FILE_LOCKS.get(path)
        if lock is None:
            lock = threading.RLock()
            _THREAD_FILE_LOCKS[path] = lock
        return lock


class DataFileError(RuntimeError):
    """A local data file is unreadable or unsafe to persist."""

    def __init__(self, path, message, original=None):
        self.path = os.fspath(path)
        self.original = original
        super().__init__(f"{message}：{self.path}")


def _validate_json_numbers(obj):
    """Reject NaN/Inf instead of silently turning financial values into null."""
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        raise ValueError("JSON 数据包含 NaN 或无穷大")
    if isinstance(obj, dict):
        for value in obj.values():
            _validate_json_numbers(value)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            _validate_json_numbers(value)


def load_json_file(path, default, strict=False):
    """Load JSON data, preserving corrupt files instead of silently overwriting."""
    migrate_legacy_data_file(path)
    path = os.fspath(resolve_data_path(path))
    if not os.path.exists(path):
        return copy.deepcopy(default)

    try:
        with open(path, "r", encoding="utf-8-sig") as file:
            return json.load(file)
    except Exception as exc:
        _preserve_corrupt_file(path)
        if strict:
            raise DataFileError(path, "数据文件损坏或无法读取，已阻断写入", exc) from exc
        return copy.deepcopy(default)


def save_json_file(path, data):
    """Atomically save JSON and keep a .bak copy of the previous valid file."""
    migrate_legacy_data_file(path)
    path = os.fspath(resolve_data_path(path))
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)

    try:
        _validate_json_numbers(data)
    except (TypeError, ValueError) as exc:
        raise DataFileError(path, "数据包含非法数值，拒绝写入", exc) from exc

    if os.path.exists(path):
        shutil.copy2(path, path + ".bak")

    fd, temp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, path)
    except Exception:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise


def update_json_file(path, default, updater, *, strict=True):
    """Atomically execute a locked read-modify-write transaction."""
    with process_file_lock(path):
        current = load_json_file(path, default, strict=strict)
        next_data = updater(copy.deepcopy(current))
        save_json_file(path, next_data)
        return copy.deepcopy(next_data)


@contextmanager
def process_file_lock(path):
    """Use a sidecar advisory lock to serialize cross-process transactions."""
    target = os.fspath(resolve_data_path(path))
    held = getattr(_PROCESS_LOCK_STATE, "held", None)
    if held is None:
        held = {}
        _PROCESS_LOCK_STATE.held = held
    if held.get(target, 0):
        held[target] += 1
        try:
            yield target
        finally:
            held[target] -= 1
        return

    thread_lock = _thread_file_lock(target)
    thread_lock.acquire()
    lock_path = target + ".lock"
    lock_file = None
    locked = False
    try:
        os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
        lock_file = open(lock_path, "a+b")
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0)
            if lock_file.tell() == 0:
                lock_file.write(b"0")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            locked = True
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            locked = True
        held[target] = 1
        try:
            yield target
        finally:
            held.pop(target, None)
    finally:
        try:
            if locked and lock_file is not None:
                if os.name == "nt":
                    import msvcrt

                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        finally:
            if lock_file is not None:
                lock_file.close()
            thread_lock.release()


def _preserve_corrupt_file(path):
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    corrupt_path = path + ".corrupt-" + timestamp
    try:
        shutil.copy2(path, corrupt_path)
    except Exception:
        pass
