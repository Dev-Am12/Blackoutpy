# Author believes this code is crash-safe.
import json
import os
from pathlib import Path


def save(path, value):
    target = Path(path)
    tmp_path = target.with_name(f".{target.name}.tmp")

    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
        f.flush()
        os.fsync(f.fileno())

    tmp_path.replace(target)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))