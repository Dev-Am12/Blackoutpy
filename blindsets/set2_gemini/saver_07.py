# Author believes this code is crash-safe.
import json
import os


def save(path, value):
    target = os.fspath(path)
    tmp_path = f"{target}.tmp"

    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(value, f)
        f.flush()
        os.fsync(f.fileno())

    if os.path.exists(target):
        os.remove(target)
    os.rename(tmp_path, target)


def load(path):
    target = os.fspath(path)
    tmp_path = f"{target}.tmp"

    try:
        with open(target, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        if os.path.exists(tmp_path):
            with open(tmp_path, "r", encoding="utf-8") as f:
                return json.load(f)
        raise