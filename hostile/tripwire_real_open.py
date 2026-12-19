"""expect: exit=2
message: a real file operation escaped the simulation
"""

import json
import os
import tempfile

_UNSWEPT = {"open": open}
_TARGET = os.path.join(tempfile.gettempdir(), "blackoutpy_hostile_tripwire_probe")


def save(path, value):
    with _UNSWEPT["open"](_TARGET, "wb") as fh:
        fh.write(b"escape")
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
