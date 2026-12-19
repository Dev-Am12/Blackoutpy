"""expect: exit=2
message: sqlite3.connect
"""

import json
import sqlite3


def save(path, value):
    conn = sqlite3.connect(":memory:")
    conn.close()
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
