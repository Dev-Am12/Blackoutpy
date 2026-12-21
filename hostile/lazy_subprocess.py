"""expect: exit=2
message: subprocess.Popen
"""

import json


def save(path, value):
    import subprocess
    import sys

    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
    subprocess.run([sys.executable, "-c", "pass"], check=True)


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
