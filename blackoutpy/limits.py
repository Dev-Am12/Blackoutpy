"""Wall-clock watchdog limits using one internal thread and async exceptions.

Limitation: code blocked inside a single C call cannot be interrupted until that
call returns to Python bytecode.
"""

from contextlib import contextmanager
import ctypes
import math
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

_PENDING_LOCK = threading.Lock()
_PENDING_MESSAGES = {}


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
    """Tracks whether a watchdog thread fired a TimeLimitError."""

    def __init__(self):
        self.fired_exc = None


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
    message = _format_timeout_message(limit)

    def _watch():
        if done.wait(limit):
            return
        exc = TimeLimitError(message)
        state.fired_exc = exc
        record_tool_error(exc)
        with _PENDING_LOCK:
            _PENDING_MESSAGES[target_tid] = message
        rc = _set_async_exc(target_tid, TimeLimitError)
        if rc > 1:
            _clear_async_exc(target_tid)

    watchdog = threading.Thread(target=_watch, daemon=True, name="blackoutpy-watchdog")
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
        done.set()
        watchdog.join(timeout=1.0)
        with _PENDING_LOCK:
            _PENDING_MESSAGES.pop(target_tid, None)
        if state.fired_exc is not None:
            _clear_async_exc(target_tid)
    if not saw_exc and state.fired_exc is not None and not get_recorded_errors():
        raise state.fired_exc
