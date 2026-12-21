# Author believes this code is crash-safe because the temporary file is renamed atomically.
import json
import os
import tempfile


def save(path, value):
    if not isinstance(value, dict):
        raise TypeError("value must be a dictionary")

    target = os.path.abspath(os.fspath(path))
    directory = os.path.dirname(target)
    filename = os.path.basename(target)
    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=directory,
            prefix=f".{filename}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temp_path = stream.name
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")

        os.replace(temp_path, target)

    except BaseException:
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except FileNotFoundError:
                pass
        raise


def load(path):
    with open(path, "r", encoding="utf-8") as stream:
        value = json.load(stream)

    if not isinstance(value, dict):
        raise ValueError("saved JSON must contain an object")

    return value