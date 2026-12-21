# Author believes this code is crash-safe.
import json
import os
import shutil


def save(path, value):
    target = os.fspath(path)
    bak_path = f"{target}.bak"

    if os.path.exists(target):
        shutil.copy2(target, bak_path)

    with open(target, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
        f.flush()
        os.fsync(f.fileno())


def load(path):
    target = os.fspath(path)
    bak_path = f"{target}.bak"

    try:
        with open(target, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        if os.path.exists(bak_path):
            with open(bak_path, "r", encoding="utf-8") as f:
                return json.load(f)
        raise