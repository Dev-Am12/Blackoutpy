"""expect: exit=2
message: ran longer than
args: --old '{"a": 1}' --new '{"a": 2}' --timeout 0.05
"""

import json
import time

_CALLS = [0]


def save(path, value):
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    _CALLS[0] += 1
    if _CALLS[0] >= 3:
        time.sleep(0.3)
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
