# Author believes this code is crash-safe.
import json
import os


def _fsync_directory(directory):
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    dir_fd = os.open(directory, flags)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def save(path, value):
    target = os.fspath(path)
    parent = os.path.dirname(os.path.abspath(target))
    tmp_path = os.path.join(parent, f".{os.path.basename(target)}.tmp")

    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise

    _fsync_directory(parent)


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)