"""Five example JSON savers (S1 to S5) and their shared loader."""

import json
import os


def load(path):
    """Read and parse a JSON value from path."""
    with open(path, "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def s1_save(path, value):
    """Overwrite the target file directly without flushing or syncing."""
    with open(path, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))


def s2_save(path, value):
    """Overwrite the target file and flush Python's buffer without syncing."""
    with open(path, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))
        f.flush()


def s3_save(path, value):
    """Write a temp file in the same directory and replace the target without syncing."""
    tmp = os.path.join(os.path.dirname(path), "state.json.tmp")
    with open(tmp, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))
    os.replace(tmp, path)


def s4_save(path, value):
    """Write and fsync a temp file, then replace the target without syncing the directory."""
    tmp = os.path.join(os.path.dirname(path), "state.json.tmp")
    with open(tmp, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def s5_save(path, value):
    """Write and fsync a temp file, replace the target, and fsync the parent directory."""
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    fd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


GALLERY = {
    "S1": ("naive overwrite", s1_save),
    "S2": ("overwrite plus flush", s2_save),
    "S3": ("temp file plus rename, no fsync", s3_save),
    "S4": ("temp file, fsync file, rename, no dir fsync", s4_save),
    "S5": ("temp file, fsync file, rename, fsync dir", s5_save),
}
