"""expect: exit=0
message: ATOMICITY   SAFE
"""

import json
import os


def save(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
    os.write(fd, json.dumps(value).encode("utf-8"))
    os.fsync(fd)
    os.close(fd)
    try:
        os.write(fd, b"after")
    except OSError:
        pass
    os.replace(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
