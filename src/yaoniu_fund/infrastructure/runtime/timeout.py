"""
Daemon-thread timeout helpers for optional external-data fetches.

Python cannot safely kill a thread that is blocked inside a third-party
network call.  These helpers therefore run the work in a daemon thread and
return to the caller once the timeout expires, so tests and short-lived scripts
are not kept alive by a stuck upstream request.
"""

import queue
import threading


def run_daemon_timeout(fn, timeout_seconds, *args, **kwargs):
    """Run fn with a wall-clock timeout.

    Returns (result, error).  error is None on success, "请求超时" on timeout,
    or the raised exception object when fn fails.
    """
    result_queue = queue.Queue(maxsize=1)

    def _target():
        try:
            result_queue.put((fn(*args, **kwargs), None))
        except Exception as exc:
            result_queue.put((None, exc))

    timeout = max(1, int(timeout_seconds or 1))
    thread = threading.Thread(target=_target, daemon=True)
    thread.start()

    try:
        return result_queue.get(timeout=timeout)
    except queue.Empty:
        return None, "请求超时"
