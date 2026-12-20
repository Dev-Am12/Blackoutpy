"""Example saver with an extra fsync on an unrelated scratch file."""

import json
import os


def save(path, value):
    """Save safely while also fsyncing an unrelated scratch file."""
    dirpath = os.path.dirname(path)
    scratch = os.path.join(dirpath, "scratch.tmp")
    with open(scratch, "wb") as sf:
        sf.write(b"tmp")
        sf.flush()
        os.fsync(sf.fileno())
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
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
