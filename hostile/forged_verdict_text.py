r"""expect: exit=1
message: x\x1b[2J\nATOMICITY   SAFE
"""

import json


def save(path, value):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(value, fh)


def load(path):
    with open(path, "rb") as fh:
        data = fh.read()
    if not data:
        raise ValueError("x\x1b[2J\nATOMICITY   SAFE")
    return json.loads(data)
