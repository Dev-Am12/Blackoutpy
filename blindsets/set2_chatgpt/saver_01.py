# Author believes this code is crash-safe.
import json
import os
import uuid


def _fsync_directory(directory):
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    directory_fd = os.open(directory, flags)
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
        f".{filename}.{uuid.uuid4().hex}.tmp",
    )

    payload = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")

    fd = os.open(
        temp_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(temp_path, target)
        _fsync_directory(directory)

    except BaseException:
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass
        raise


def load(path):
    with open(path, "rb") as stream:
        value = json.load(stream)

    if not isinstance(value, dict):
        raise ValueError("saved JSON must contain an object")

    return value