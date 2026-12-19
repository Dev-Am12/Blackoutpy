"""expect: exit=2
message: os.link
"""

import json
import os


def save(path, value):
    os.link(path, path + ".hard")
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
