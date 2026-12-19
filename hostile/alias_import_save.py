"""expect: exit=0
message: ATOMICITY   SAFE
"""

import json
import os
from os import fsync, replace


def save(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        fsync(fh.fileno())
    replace(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        fsync(dfd)
    finally:
        os.close(dfd)


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
