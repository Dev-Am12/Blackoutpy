"""expect: exit=0
message: ATOMICITY   SAFE
"""

import json
import os
import shutil


def save(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    shutil.move(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
