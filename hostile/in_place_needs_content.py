"""expect: exit=2
message: then retries with an empty data/state.json
"""

import json


def save(path, value):
    with open(path, "rb") as fh:
        json.loads(fh.read().decode("utf-8"))
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
