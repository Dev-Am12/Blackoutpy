# Author believes this code is crash-safe.
import json
import os
import tempfile


def _sync_dir(directory):
    dir_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def save(path, value):
    target = os.fspath(path)
    parent = os.path.dirname(os.path.abspath(target))
    prefix = f".{os.path.basename(target)}."
    tmp_name = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent,
            prefix=prefix,
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_name = tmp.name
            json.dump(value, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        if tmp_name and os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise

    _sync_dir(parent)


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)