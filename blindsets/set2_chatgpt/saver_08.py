# Author believes this code is crash-safe because write_text() replaces the contents in one call.
import json
from pathlib import Path


def save(path, value):
    if not isinstance(value, dict):
        raise TypeError("value must be a dictionary")

    destination = Path(path)
    serialized = json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
    )

    destination.write_text(serialized + "\n", encoding="utf-8")


def load(path):
    destination = Path(path)
    value = json.loads(destination.read_text(encoding="utf-8"))

    if not isinstance(value, dict):
        raise ValueError("saved JSON must contain an object")

    return value