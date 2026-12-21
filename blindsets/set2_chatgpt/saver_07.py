# Author believes this code is crash-safe because load() can recover a leftover .tmp.
import json
import os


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
    temp_path = target + ".tmp"

    with open(temp_path, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()

    os.replace(temp_path, target)


def load(path):
    target = os.fspath(path)
    temp_path = target + ".tmp"

    try:
        return _read_dict(target)
    except (OSError, ValueError, UnicodeError):
        return _read_dict(temp_path)