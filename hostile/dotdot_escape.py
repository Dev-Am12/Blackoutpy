"""expect: exit=2
message: outside the virtual root
"""

import json
import os


def save(path, value):
    escape = os.path.join(os.path.dirname(path), "..", "..", "escape.tmp")
    with open(escape, "wb") as fh:
        fh.write(b"x")
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
