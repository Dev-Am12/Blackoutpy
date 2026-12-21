# Author believes this code is not crash-safe.
import json

BUFFER_SIZE = 204_800
CHUNK_SIZE = 32_768


def _wrap_state(value):
    return {
        "version": 1,
        "state": value,
        "scratch_buffer": " " * BUFFER_SIZE,
    }


def save(path, value):
    raw = json.dumps(_wrap_state(value)).encode("utf-8")
    with open(path, "wb") as f:
        for offset in range(0, len(raw), CHUNK_SIZE):
            f.write(raw[offset : offset + CHUNK_SIZE])
        f.flush()


def load(path):
    with open(path, "rb") as f:
        envelope = json.loads(f.read().decode("utf-8"))
    return envelope["state"]