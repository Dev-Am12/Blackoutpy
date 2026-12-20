"""expect: exit=0
message: accepted:
"""

import json
import os


def save(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    old_mask = os.umask(0o077)
    try:
        with open(tmp, "wb") as fh:
            fh.write(json.dumps(value).encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
    finally:
        os.umask(old_mask)
    os.replace(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
