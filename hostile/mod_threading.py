"""expect: exit=2
message: threading.Thread.start
"""

import json
import threading


def save(path, value):
    t = threading.Thread(target=lambda: None)
    t.start()
    t.join()
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
