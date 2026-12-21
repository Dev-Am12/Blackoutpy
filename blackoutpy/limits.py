"""Wall-clock watchdog limits using one internal thread and async exceptions.

Limitation: code blocked inside a single C call cannot be interrupted until that
call returns to Python bytecode.
"""

from contextlib import contextmanager
import ctypes
import math
import os
import threading

from blackoutpy.errors import (
    BlackoutpyError,
    SWALLOWED_SUFFIX,
    UsageError,
    get_recorded_errors,
    record_tool_error,
)


DEFAULT_WORKLOAD_TIMEOUT = 30.0
DEFAULT_CHECKS_TIMEOUT = 120.0
HARD_EXIT_GRACE = 5.0

_REAL_OS_WRITE = os.write
_REAL_OS_EXIT = os._exit
_HARD_EXIT_ENABLED = False

_PENDING_LOCK = threading.Lock()
_PENDING_MESSAGES = {}


def set_hard_exit(enabled):
    """Enable or disable hard os._exit(2) fallback when a timeout is repeatedly swallowed."""
    global _HARD_EXIT_ENABLED
    _HARD_EXIT_ENABLED = bool(enabled)


def is_hard_exit_enabled():
    """Return True when the watchdog may hard-exit the process after the grace period."""
    return _HARD_EXIT_ENABLED


def _format_timeout_message(seconds):
    return (
        f"the code under test ran longer than {seconds:g} seconds; "
        "it may be stuck in a loop (limits can be changed with --timeout)"
    )


def validate_timeout(value, flag="--timeout"):
    """Validate that a timeout is a positive finite number (not bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise UsageError(f"invalid value for {flag}: {value!r} (expected positive seconds)")
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0.0:
        raise UsageError(f"invalid value for {flag}: {value!r} (expected positive seconds)")
    return seconds


class TimeLimitError(BlackoutpyError):
    """Raised when a workload or property check exceeds its wall-clock time limit."""

    def __init__(self, message=None):
        if message is None:
            tid = threading.get_ident()
            with _PENDING_LOCK:
                message = _PENDING_MESSAGES.pop(tid, None)
            if message is None:
                message = "the code under test exceeded its wall-clock time limit"
        super().__init__(message)


class _WatchdogState:
    """Tracks whether a watchdog thread fired a TimeLimitError or closed."""

    def __init__(self):
        self.fired_exc = None
        self.closed = False


def _set_async_exc(tid, exc_type):
    api = ctypes.pythonapi.PyThreadState_SetAsyncExc
    api.argtypes = [ctypes.c_ulong, ctypes.py_object]
    api.restype = ctypes.c_int
    return api(ctypes.c_ulong(tid), ctypes.py_object(exc_type))


def _clear_async_exc(tid):
    api = ctypes.pythonapi.PyThreadState_SetAsyncExc
    api.argtypes = [ctypes.c_ulong, ctypes.c_void_p]
    api.restype = ctypes.c_int
    return api(ctypes.c_ulong(tid), ctypes.c_void_p(0))


def _write_stderr_raw(text):
    data = text.encode("utf-8", errors="replace")
    view = memoryview(data)
    written = 0
    while written < len(view):
        try:
            step = _REAL_OS_WRITE(2, view[written:])
        except OSError:
            return
        if step <= 0:
            return
        written += step


def _run_watchdog(state, lock, done, limit, target_tid, message):
    """Inject one TimeLimitError; on the CLI, end a process that does not stop after it."""
    if done.wait(limit):
        return
    exc = TimeLimitError(message)
    with lock:
        if state.closed:
            return
        state.fired_exc = exc
        record_tool_error(exc)
        with _PENDING_LOCK:
            _PENDING_MESSAGES[target_tid] = message
        if _set_async_exc(target_tid, TimeLimitError) > 1:
            _clear_async_exc(target_tid)
    if done.wait(HARD_EXIT_GRACE) or not _HARD_EXIT_ENABLED:
        return
    _write_stderr_raw(
        f"blackoutpy: error: {message}; "
        "the code caught the timeout, so the process was ended\n"
    )
    _REAL_OS_EXIT(2)


def _close_block(state, lock, done, target_tid):
    """Stop the watchdog and drop a pending injection. Safe to call twice."""
    with lock:
        state.closed = True
        done.set()
        if state.fired_exc is not None:
            _clear_async_exc(target_tid)


@contextmanager
def time_limit(seconds):
    """Raise TimeLimitError into the current thread if the block exceeds seconds."""
    state = _WatchdogState()
    if seconds is None:
        yield state
        return
    limit = validate_timeout(seconds)
    target_tid = threading.get_ident()
    done = threading.Event()
    lock = threading.Lock()
    message = _format_timeout_message(limit)

    watchdog = threading.Thread(
        target=_run_watchdog,
        args=(state, lock, done, limit, target_tid, message),
        daemon=True,
        name="blackoutpy-watchdog",
    )
    watchdog._blackoutpy_internal = True  # noqa: SLF001
    watchdog.start()
    saw_exc = False
    try:
        yield state
    except TimeLimitError as exc:
        saw_exc = True
        if state.fired_exc is not None and SWALLOWED_SUFFIX not in str(exc):
            raise state.fired_exc from None
        raise
    except BaseException:
        saw_exc = True
        raise
    finally:
        try:
            _close_block(state, lock, done, target_tid)
        except TimeLimitError:
            # The one injection landed inside the cleanup; it cannot happen twice.
            _close_block(state, lock, done, target_tid)
            raise
        watchdog.join(timeout=1.0)
        with _PENDING_LOCK:
            _PENDING_MESSAGES.pop(target_tid, None)
    if not saw_exc and state.fired_exc is not None and not get_recorded_errors():
        raise state.fired_exc
