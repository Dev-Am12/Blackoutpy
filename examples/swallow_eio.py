"""Example saver that is correct on a healthy disk but swallows a failed fsync."""

import json
import os


def save(path, value):
    """Write a temp file, fsync it, rename it and fsync the directory; ignore fsync errors."""
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass  # the kernel has reported that the data may not be on disk; carry on anyway
    os.replace(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def load(path):
    """Read and parse a JSON value from path."""
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
