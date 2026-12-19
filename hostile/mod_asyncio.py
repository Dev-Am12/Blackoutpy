"""expect: exit=2
message: asyncio.run
"""

import asyncio
import json


def save(path, value):
    coro = asyncio.sleep(0)
    try:
        asyncio.run(coro)
    finally:
        coro.close()
    with open(path, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))


def load(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
