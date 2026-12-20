"""expect: exit=1
message: observation: expanded to include data/state.json.bak
"""

import json
import os


def save(path, value):
    dirpath = os.path.dirname(path)
    bak = os.path.join(dirpath, "state.json.bak")
    if os.path.exists(path):
        with open(path, "rb") as src, open(bak, "wb") as dst:
            dst.write(src.read())
            dst.flush()
            os.fsync(dst.fileno())
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def load(path):
    try:
        with open(path, "rb") as fh:
            return json.loads(fh.read().decode("utf-8"))
    except Exception:
        with open(path + ".bak", "rb") as fh:
            return json.loads(fh.read().decode("utf-8"))
