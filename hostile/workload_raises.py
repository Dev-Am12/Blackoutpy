"""expect: exit=2
message: RuntimeError: hostile boom
"""

import json


def save(path, value):
    raise RuntimeError("hostile boom")


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
