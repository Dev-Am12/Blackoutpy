"""expect: exit=2
message: relative path 'rel_state.tmp' resolves against
"""

import json


def save(path, value):
    with open("rel_state.tmp", "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
