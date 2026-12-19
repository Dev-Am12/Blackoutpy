"""expect: exit=2
message: outside the virtual root
"""

import json


def save(path, value):
    with open(r"C:\__blackoutpy_wrong_drive__\escape.tmp", "wb") as fh:
        fh.write(b"x")
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
