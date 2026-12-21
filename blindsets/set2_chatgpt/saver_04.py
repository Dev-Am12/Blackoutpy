# Author believes this code is not crash-safe.
import json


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