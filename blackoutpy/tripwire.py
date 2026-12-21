"""Lazy CPython audit-hook tripwire catching real file writes escaping simulation."""

from contextlib import contextmanager
import os
import sys

from blackoutpy.classification import MODULE_REFUSALS
from blackoutpy.errors import UnsupportedCallError, raise_tool_error


_REFUSAL_EVENTS = {
    "sqlite3.connect": "sqlite3.connect",
    "subprocess.Popen": "subprocess.Popen",
    "mmap.__new__": "mmap.mmap",
}
_WATCHED_EVENTS = frozenset((
    "os.rename",
    "os.remove",
    "os.mkdir",
    "os.rmdir",
    "os.truncate",
    "os.link",
    "os.symlink",
    "os.chmod",
    "os.utime",
))
_WRITE_FLAG_MASK = (
    os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
)
_WRITE_MODE_CHARS = frozenset(("w", "a", "x", "+"))

_INSTALLED = False
_HOOK_INSTALL_COUNT = 0
_ACTIVE = False
_EXEMPT = 0


def _is_int_fd(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_write_open(args):
    if not args:
        return False
    path = args[0]
    if _is_int_fd(path) or not isinstance(path, (str, bytes)):
        return False
    mode = args[1] if len(args) > 1 else None
    flags = args[2] if len(args) > 2 else 0
    if isinstance(mode, str) and any(ch in _WRITE_MODE_CHARS for ch in mode):
        return True
    if _is_int_fd(flags) and (flags & _WRITE_FLAG_MASK) != 0:
        return True
    return False


def _audit_hook(event, args):
    if not _ACTIVE or _EXEMPT > 0:
        return
    if event in _REFUSAL_EVENTS:
        key = _REFUSAL_EVENTS[event]
        raise_tool_error(UnsupportedCallError(f"`{key}` {MODULE_REFUSALS[key]}"))
    if event == "open":
        if not _is_write_open(args):
            return
        arg = args[0]
    elif event in _WATCHED_EVENTS:
        if args and _is_int_fd(args[0]):
            return
        arg = args[0] if args else ""
    else:
        return
    raise_tool_error(UnsupportedCallError(
        f"a real file operation escaped the simulation: {event} {arg!r}; "
        "the code under test used a function Blackoutpy does not intercept "
        "(for example io.FileIO, or a function captured before the check started); "
        "use open() or the os functions listed in the README"
    ))


def ensure_installed():
    """Install the process-wide audit hook at most once."""
    global _INSTALLED, _HOOK_INSTALL_COUNT
    if _INSTALLED:
        return
    sys.addaudithook(_audit_hook)
    _INSTALLED = True
    _HOOK_INSTALL_COUNT += 1


def hook_install_count():
    """Return how many times this module registered an audit hook."""
    return _HOOK_INSTALL_COUNT


def is_active():
    """Return True when the tripwire is currently guarding a session."""
    return _ACTIVE


def set_active(flag):
    """Enable or disable the tripwire (installing lazily on enable)."""
    global _ACTIVE
    prev = _ACTIVE
    if flag:
        ensure_installed()
    _ACTIVE = bool(flag)
    return prev


@contextmanager
def exempt():
    """Temporarily suspend the tripwire for tool code that must write for real."""
    global _EXEMPT
    _EXEMPT += 1
    try:
        yield
    finally:
        _EXEMPT -= 1
