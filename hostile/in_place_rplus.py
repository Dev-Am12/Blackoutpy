"""expect: exit=0
message: save(old) needs an existing file
"""

import json
import os


def save(path, value):
    with open(path, "r+b") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.truncate()
        fh.flush()
        os.fsync(fh.fileno())


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
