"""Eight example savers: JSON replace savers (S1 to S5) and append-log savers (S6 to S8)."""

import json
import os
import struct
import zlib

from blackoutpy import ack
from blackoutpy.checks import is_prefix_of, old_or_new, records_acked


def load(path):
    """Read and parse a JSON value from path."""
    with open(path, "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def s1_save(path, value):
    """Overwrite the target file directly without flushing or syncing."""
    with open(path, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))


def s2_save(path, value):
    """Overwrite the target file and flush Python's buffer without syncing."""
    with open(path, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))
        f.flush()


def s3_save(path, value):
    """Write a temp file in the same directory and replace the target without syncing."""
    tmp = os.path.join(os.path.dirname(path), "state.json.tmp")
    with open(tmp, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))
    os.replace(tmp, path)


def s4_save(path, value):
    """Write and fsync a temp file, then replace the target without syncing the directory."""
    tmp = os.path.join(os.path.dirname(path), "state.json.tmp")
    with open(tmp, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def s5_save(path, value):
    """Write and fsync a temp file, replace the target, and fsync the parent directory."""
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as f:
        f.write(json.dumps(value).encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    fd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


GALLERY = {
    "S1": ("naive overwrite", s1_save),
    "S2": ("overwrite plus flush", s2_save),
    "S3": ("temp file plus rename, no fsync", s3_save),
    "S4": ("temp file, fsync file, rename, no dir fsync", s4_save),
    "S5": ("temp file, fsync file, rename, fsync dir", s5_save),
}

LOG_RECORD_0 = bytes(ord("A") + (i % 26) for i in range(1024))
LOG_RECORD_1 = bytes(ord("A") + ((i + 7) % 26) for i in range(1024))


def _frame_log6(payload):
    return struct.pack(">I", len(payload)) + payload


def _frame_log7(payload):
    body = struct.pack(">I", len(payload)) + payload
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return body + struct.pack(">I", crc)


def read_log6(path):
    """Read length-prefixed records without checksum; stop on zero length or truncation."""
    with open(path, "rb") as f:
        data = f.read()
    records = []
    pos = 0
    total = len(data)
    while total - pos >= 4:
        length = int.from_bytes(data[pos : pos + 4], "big")
        pos += 4
        if length == 0 or total - pos < length:
            break
        records.append(data[pos : pos + length])
        pos += length
    return records


def read_log7(path):
    """Read length-prefixed CRC32-checked records; stop on zero length, truncation, or bad CRC."""
    with open(path, "rb") as f:
        data = f.read()
    records = []
    pos = 0
    total = len(data)
    while total - pos >= 4:
        raw_len = data[pos : pos + 4]
        length = int.from_bytes(raw_len, "big")
        pos += 4
        if length == 0 or total - pos < length + 4:
            break
        payload = data[pos : pos + length]
        expected_crc = int.from_bytes(data[pos + length : pos + length + 4], "big")
        actual_crc = zlib.crc32(raw_len + payload) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            break
        records.append(payload)
        pos += length + 4
    return records


def s6_save(root):
    """Append a length-prefixed record (no checksum) in one write, fsync, then ack."""
    target = os.path.join(root, "d", "log")
    frame = _frame_log6(LOG_RECORD_1)
    with open(target, "ab") as f:
        f.write(frame)
        f.flush()
        os.fsync(f.fileno())
    ack("new")


def s7_save(root):
    """Append a length-prefixed CRC32-checked record in one write, fsync, then ack."""
    target = os.path.join(root, "d", "log")
    frame = _frame_log7(LOG_RECORD_1)
    with open(target, "ab") as f:
        f.write(frame)
        f.flush()
        os.fsync(f.fileno())
    ack("new")


def s8_save(root):
    """Append a length-prefixed CRC32-checked record in one write, ack before fsync."""
    target = os.path.join(root, "d", "log")
    frame = _frame_log7(LOG_RECORD_1)
    with open(target, "ab") as f:
        f.write(frame)
        f.flush()
        ack("new")
        os.fsync(f.fileno())


def s9_save(root):
    """Write temp file, retry fsync after EIO, rename, fsync directory, then ack."""
    dirpath = os.path.join(root, "d")
    tmp = os.path.join(dirpath, "tmp")
    target = os.path.join(dirpath, "settings")
    with open(tmp, "wb") as f:
        f.write(b"NEW")
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            os.fsync(f.fileno())
    os.replace(tmp, target)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)
    ack("new")


def _s9_durability(root, acked):
    if "new" not in acked:
        return True
    target = os.path.join(root, "d", "settings")
    try:
        with open(target, "rb") as f:
            data = f.read()
    except OSError as exc:
        return f"reading 'd/settings' raised {type(exc).__name__}: {exc}"
    if data == b"NEW":
        return True
    return f"acknowledged state requires b'NEW' in 'd/settings', got {data!r}"


def _log_checks(reader):
    recs = [LOG_RECORD_0, LOG_RECORD_1]
    return {
        "ATOMICITY": is_prefix_of("d/log", reader, recs),
        "DURABILITY": records_acked("d/log", reader, recs),
    }


LOG_GALLERY = {
    "S6": {
        "title": "append log: length prefix, no checksum, reader rejects length 0, fsync before ack",
        "save": s6_save,
        "setup": {"dirs": ["d"], "files": {"d/log": _frame_log6(LOG_RECORD_0)}},
        "checks": _log_checks(read_log6),
        "reader": read_log6,
    },
    "S7": {
        "title": "append log: length prefix plus CRC32, fsync before ack",
        "save": s7_save,
        "setup": {"dirs": ["d"], "files": {"d/log": _frame_log7(LOG_RECORD_0)}},
        "checks": _log_checks(read_log7),
        "reader": read_log7,
    },
    "S8": {
        "title": "append log: length prefix plus CRC32, ack before fsync",
        "save": s8_save,
        "setup": {"dirs": ["d"], "files": {"d/log": _frame_log7(LOG_RECORD_0)}},
        "checks": _log_checks(read_log7),
        "reader": read_log7,
    },
    "S9": {
        "title": "retry fsync after EIO, rename, fsync directory, then ack",
        "save": s9_save,
        "setup": {"dirs": ["d"], "files": {"d/settings": b"OLD"}},
        "checks": {
            "ATOMICITY": old_or_new("d/settings", b"OLD", b"NEW"),
            "DURABILITY": _s9_durability,
        },
        "fsync_fail": 1,
    },
}
