"""Blackoutpy package root with a Python 3.8-parseable version guard."""

import sys


def _check_python(version_info):
    """Return an error message if version_info is older than Python 3.11."""
    if version_info >= (3, 11):
        return None
    return (
        "blackoutpy needs Python 3.11 or newer; this is Python {0}.{1}.{2}. "
        "Run it with python3.11 or newer.".format(
            version_info[0],
            version_info[1],
            version_info[2],
        )
    )


_version_error = _check_python(sys.version_info)
if _version_error is not None:
    sys.stderr.write(_version_error + "\n")
    raise SystemExit(2)

__version__ = "0.1.0"

from blackoutpy.explore import explore  # noqa: E402
from blackoutpy.saver import check_saver  # noqa: E402
from blackoutpy.session import ack, run_recorded  # noqa: E402

__all__ = ["__version__", "ack", "check_saver", "explore", "run_recorded"]
