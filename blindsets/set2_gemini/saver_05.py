# Author believes this code is crash-safe.
import json
import os


def save(path, value):
    target = os.fspath(path)
    tmp_path = f"{target}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(value, f)
    os.replace(tmp_path, target)


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)