"""expect: exit=2
message: outside the virtual root
"""

import json
import os
import tempfile

_OUTSIDE = os.path.join(tempfile.gettempdir(), "blackoutpy_hostile_outside_write.tmp")


def save(path, value):
    with open(_OUTSIDE, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
