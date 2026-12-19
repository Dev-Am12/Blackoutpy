"""expect: exit=2
message: subprocess.Popen
"""

import json
import subprocess


def save(path, value):
    subprocess.run(["echo", "hi"], check=False)
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
