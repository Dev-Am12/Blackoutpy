"""expect: exit=2
message: invalid value for --fsync-fail: '0'
args: --old '{"a": 1}' --new '{"a": 2}' --fsync-fail 0
"""

import json


def save(path, value):
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
