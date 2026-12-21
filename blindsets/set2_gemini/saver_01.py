# Author believes this code is crash-safe.
import json
import os


def save(path, value):
    target = os.fspath(path)
    parent = os.path.dirname(os.path.abspath(target))
    tmp_path = os.path.join(parent, f".{os.path.basename(target)}.{os.getpid()}.tmp")
    payload = json.dumps(value).encode("utf-8")

    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(tmp_path, flags, 0o644)
    try:
        with os.fdopen(fd, "wb") as f:
            fd = -1
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        if fd != -1:
            os.close(fd)
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise

    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    dir_fd = os.open(parent, dir_flags)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def load(path):
    fd = os.open(os.fspath(path), os.O_RDONLY)
    with os.fdopen(fd, "rb") as f:
        return json.load(f)