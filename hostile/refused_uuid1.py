"""expect: exit=2
message: uuid.uuid1
"""

import json
import os


def save(path, value):
    import uuid

    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, f"{uuid.uuid1().hex}.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
