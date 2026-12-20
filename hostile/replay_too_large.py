"""expect: exit=2
message: too many torn-write combinations
args: replay bp1.eyJrIjo0MiwibG9nIjoiNmY1NTUxYWVmOTRkZmRhYyIsIm1vZGVsIjoicmVsYXhlZCIsInNlZWQiOjAsInRvcm4iOnRydWUsInYiOjEsIndvcmxkIjpbMSwzLDUsNyw5LDExLDEzLDE1LDE3LDE5LDIxLDIzLDI1LDI3LDI5LDMxLDMzLDM1LDM3LDM5LDQxLDQzLDQ1LDQ3LDQ5LDUxLDUzLDU1LDU3LDU5XX0 --old '{"a": 1}' --new '{"a": 2}'
"""

import json


def save(path, value):
    with open(path, "wb", buffering=0) as fh:
        for _ in range(39):
            fh.write(b"X" * 2048)
        fh.write(json.dumps(value).encode("utf-8").ljust(2048))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read()[-2048:].decode("utf-8"))
