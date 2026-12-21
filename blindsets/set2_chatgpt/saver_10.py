# Author believes this code is crash-safe because the file is closed after writing.
import json


LARGE_SAMPLE_VALUE = {
    "session_id": "session-2026-001",
    "status": "active",
    "message": "x" * 200_000,
}


def save(path, value):
    if not isinstance(value, dict):
        raise TypeError("value must be a dictionary")

    with open(path, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False)
        stream.write("\n")


def load(path):
    with open(path, "r", encoding="utf-8") as stream:
        value = json.load(stream)

    if not isinstance(value, dict):
        raise ValueError("saved JSON must contain an object")

    return value