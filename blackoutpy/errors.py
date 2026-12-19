"""Exception hierarchy for Blackoutpy (all carry exit_code = 2)."""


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
