# Author believes this code is crash-safe.
import json
import os
import secrets


def _temp_path_for(target):
    parent = os.path.dirname(os.path.abspath(target))
    name = os.path.basename(target)
    token = secrets.token_hex(6)
    return os.path.join(parent, f".{name}.{token}.tmp"), parent


def _sync_parent(parent):
    dir_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _atomic_write_bytes(target, data):
    tmp_path, parent = _temp_path_for(target)
    try:
        with open(tmp_path, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    _sync_parent(parent)


def save(path, value):
    encoded = json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")
    _atomic_write_bytes(os.fspath(path), encoded)


def load(path):
    with open(path, "rb") as f:
        return json.loads(f.read().decode("utf-8"))