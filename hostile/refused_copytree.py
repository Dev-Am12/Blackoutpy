"""expect: exit=2
message: shutil.copytree
"""

import json
import os
import shutil


def save(path, value):
    dirpath = os.path.dirname(path)
    shutil.copytree(dirpath, dirpath + "_bak")
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
