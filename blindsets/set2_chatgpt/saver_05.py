# Author believes this code is not crash-safe because the rename is not synced.
import json
import os


def save(path, value):
    if not isinstance(value, dict):
        raise TypeError("value must be a dictionary")

    target = os.path.abspath(os.fspath(path))
    temp_path = target + ".tmp"

    with open(temp_path, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())

    # The temporary file is synced, but the directory entry change is not.
    os.replace(temp_path, target)


def load(path):
    with open(path, "r", encoding="utf-8") as stream:
        value = json.load(stream)

    if not isinstance(value, dict):
        raise ValueError("saved JSON must contain an object")

    return value