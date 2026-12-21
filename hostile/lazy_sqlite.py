"""expect: exit=2
message: sqlite3.connect
"""

import json


def save(path, value):
    import sqlite3

    sqlite3.connect(":memory:").close()
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
