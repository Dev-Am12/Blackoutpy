"""expect: exit=2
message: ran longer than
args: --old '{"a": 1}' --new '{"a": 2}' --timeout 0.05
"""

import json


def save(path, value):
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    while True:
        pass
