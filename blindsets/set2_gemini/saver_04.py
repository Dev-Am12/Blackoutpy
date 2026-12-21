# Author believes this code is not crash-safe.
import json


def save(path, value):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2, sort_keys=True)


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)