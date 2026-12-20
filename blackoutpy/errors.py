"""Exception hierarchy for Blackoutpy (all carry exit_code = 2) and error recording."""

import ntpath
import os


EQUAL_OLD_NEW_MSG = (
    "old and new are equal: nothing changes, so a lost save cannot be told "
    "from a completed one; pass two different values"
)

SWALLOWED_SUFFIX = (
    "; the code under test caught this error and carried on, "
    "so any verdict would describe a different program"
)

_RECORDED_ERRORS = None


class BlackoutpyError(Exception):
    """Base exception for tool, workload, and usage errors."""

    exit_code = 2


class UnsupportedCallError(BlackoutpyError):
    """Raised when a workload invokes an unmodelled or disallowed operation."""


class WorkloadError(BlackoutpyError):
    """Raised when a workload raises or makes no file change under the virtual root."""


class NondeterminismError(BlackoutpyError):
    """Raised when repeated runs of a workload produce different operation logs."""


class UsageError(BlackoutpyError):
    """Raised for invalid CLI or API arguments."""


def begin_error_recording():
    """Start a fresh session-scoped tool error list and return the previous one."""
    global _RECORDED_ERRORS
    prev = _RECORDED_ERRORS
    _RECORDED_ERRORS = []
    return prev


def end_error_recording(prev):
    """Restore the previous tool error list and return the drained list."""
    global _RECORDED_ERRORS
    recorded = [] if _RECORDED_ERRORS is None else _RECORDED_ERRORS
    _RECORDED_ERRORS = prev
    return recorded


def get_recorded_errors():
    """Return the active session's tool error list (empty outside a session)."""
    return [] if _RECORDED_ERRORS is None else _RECORDED_ERRORS


def record_tool_error(exc):
    """Record a deliberate tool error in the active session and return it."""
    if _RECORDED_ERRORS is not None:
        _RECORDED_ERRORS.append(exc)
    return exc


def raise_tool_error(exc):
    """Record a deliberate tool error in the active session and raise it."""
    record_tool_error(exc)
    raise exc


def raise_if_swallowed(recorded_errors, raised=None):
    """Raise the first recorded tool error (with suffix if swallowed or replaced)."""
    if not recorded_errors:
        return
    first = recorded_errors[0]
    if raised is first:
        return
    if raised is None:
        raise type(first)(f"{first}{SWALLOWED_SUFFIX}")
    raise type(first)(f"{first}{SWALLOWED_SUFFIX}") from raised


def is_absolute_path(raw, path_mod=None):
    """Version-independent absolute-path check (ntpath.isabs changed in Python 3.13)."""
    mod = os.path if path_mod is None else path_mod
    is_win = mod is ntpath or getattr(mod, "sep", "/") == "\\"
    if not is_win:
        return mod.isabs(raw)
    return mod.splitdrive(raw)[1][:1] in ("\\", "/")


def reject_outside_root(path, root, *, path_mod=None):
    """Record and raise UnsupportedCallError for a disallowed path outside the virtual root."""
    if not (isinstance(path, int) and not isinstance(path, bool)):
        try:
            raw = os.fspath(path)
        except TypeError:
            raw = None
        if isinstance(raw, str) and not is_absolute_path(raw, path_mod=path_mod):
            raise_tool_error(UnsupportedCallError(
                f"relative path '{raw}' resolves against the real working directory, "
                "outside the virtual root; build paths from the path argument that save() receives"
            ))
    raise_tool_error(UnsupportedCallError(
        f"write access outside the virtual root is not allowed: {path!r} "
        f"(save under {root!r} instead)"
    ))
