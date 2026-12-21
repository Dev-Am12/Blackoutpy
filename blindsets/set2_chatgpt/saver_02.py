# Author believes this code is crash-safe.
import json
import os
import uuid


def _sync_parent_directory(directory):
    directory_fd = os.open(
        directory,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
    )
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def save(path, value):
    if not isinstance(value, dict):
        raise TypeError("value must be a dictionary")

    target = os.path.abspath(os.fspath(path))
    directory = os.path.dirname(target)
    filename = os.path.basename(target)

    temp_path = os.path.join(
        directory,
        f".{filename}.{uuid.uuid4().hex}.pending",
    )

    try:
        with open(temp_path, "x", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(temp_path, target)
        _sync_parent_directory(directory)

    except BaseException:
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