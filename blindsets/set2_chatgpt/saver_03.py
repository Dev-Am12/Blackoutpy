# Author believes this code is crash-safe.
import json
import os
import uuid


def _fsync_directory(directory):
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(directory, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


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

    payload = json.dumps(value, ensure_ascii=False).encode("utf-8")

    fd = os.open(
        temp_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    try:
        offset = 0
        while offset < len(payload):
            written = os.write(fd, payload[offset:])
            if written == 0:
                raise OSError("failed to write temporary file")
            offset += written

        os.fsync(fd)
    except BaseException:
        os.close(fd)
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass
        raise
    else:
        os.close(fd)

    try:
        os.replace(temp_path, target)
        _fsync_directory(directory)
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