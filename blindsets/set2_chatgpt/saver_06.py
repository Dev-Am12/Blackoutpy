# Author believes this code is crash-safe because it keeps a backup.
import json
import os
import shutil


def _read_dict(path):
    with open(path, "r", encoding="utf-8") as stream:
        value = json.load(stream)

    if not isinstance(value, dict):
        raise ValueError("saved JSON must contain an object")

    return value


def save(path, value):
    if not isinstance(value, dict):
        raise TypeError("value must be a dictionary")

    target = os.fspath(path)
    backup_path = target + ".bak"

    if os.path.exists(target):
        shutil.copy2(target, backup_path)

    with open(target, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def load(path):
    target = os.fspath(path)

    try:
        return _read_dict(target)
    except (OSError, ValueError, UnicodeError):
        return _read_dict(target + ".bak")