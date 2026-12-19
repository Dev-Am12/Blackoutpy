"""expect: exit=1
message: ATOMICITY   UNSAFE
"""

import json
import os
import shutil


def save(path, value):
    if os.path.exists(path):
        shutil.copy(path, path + ".bak")
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
