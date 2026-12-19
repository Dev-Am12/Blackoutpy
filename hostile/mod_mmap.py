"""expect: exit=2
message: mmap.mmap
"""

import json
import mmap


def save(path, value):
    with mmap.mmap(-1, 16) as buf:
        buf[:1] = b"x"
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
