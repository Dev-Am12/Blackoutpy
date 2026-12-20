"""expect: exit=2
message: datetime
"""

import datetime
import json
import os
import time


def save(path, value):
    time.sleep(0.05)
    side = os.path.join(os.path.dirname(path), "ts.txt")
    with open(side, "wb") as tf:
        tf.write(datetime.datetime.now().isoformat().encode("utf-8"))
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
