"""Controlled EIO injection for simulated file fsync and fdatasync calls."""

import errno
import os

from blackoutpy.errors import UsageError


def parse_fsync_fail(value):
    """Validate and normalize fsync_fail (None, positive int, or 'each')."""
    if value is None:
        return None
    if value == "each":
        return "each"
    if isinstance(value, bool):
        raise UsageError(
            f"invalid value for --fsync-fail: '{value}' (expected a positive integer or 'each')"
        )
    if isinstance(value, int):
        if value >= 1:
            return value
        raise UsageError(
            f"invalid value for --fsync-fail: '{value}' (expected a positive integer or 'each')"
        )
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isascii() and stripped.isdigit():
            parsed = int(stripped)
            if parsed >= 1:
                return parsed
    raise UsageError(
        f"invalid value for --fsync-fail: '{value}' (expected a positive integer or 'each')"
    )


class FsyncFault:
    """Count file fsync/fdatasync calls in one run and optionally raise EIO on call N."""

    def __init__(self, plan=None):
        """Create a per-run fault tracker with plan None or a positive call index N."""
        if plan is not None and (isinstance(plan, bool) or not isinstance(plan, int) or plan < 1):
            raise UsageError(
                f"invalid value for --fsync-fail: '{plan}' (expected a positive integer or 'each')"
            )
        self.plan = plan
        self.count = 0
        self.paths = []
        self.fired = False
        self.injected_error = None

    def should_fail_next(self, inode, path=""):
        """Record one file fsync/fdatasync call and return True if it must fail with EIO."""
        self.count += 1
        self.paths.append((inode, path))
        if self.plan is not None and self.count == self.plan:
            self.fired = True
            return True
        return False

    def make_error(self):
        """Build, remember, and return a fresh OSError(errno.EIO, os.strerror(errno.EIO))."""
        err = OSError(errno.EIO, os.strerror(errno.EIO))
        self.injected_error = err
        return err
