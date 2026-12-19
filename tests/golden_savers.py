"""Real Python byte-saver functions S1 to S8 matching tests/golden_verdicts.json."""

import os
import struct
import zlib

from blackoutpy import ack


OLD_CONTENT = b"OLD"
NEW_CONTENT = b"NEW"
RECORD_0 = bytes(ord("A") + (i % 26) for i in range(1024))
RECORD_1 = bytes(ord("A") + ((i + 7) % 26) for i in range(1024))


def _frame_log6(payload):
    return struct.pack(">I", len(payload)) + payload


def _frame_log7(payload):
    body = struct.pack(">I", len(payload)) + payload
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return body + struct.pack(">I", crc)


def s1_save(root):
    """S1: naive overwrite (open 'wb', write, close) then ack."""
    target = os.path.join(root, "d", "settings")
    with open(target, "wb") as f:
        f.write(NEW_CONTENT)
    ack("new")


def s2_save(root):
    """S2: overwrite plus flush, no fsync, then ack."""
    target = os.path.join(root, "d", "settings")
    with open(target, "wb") as f:
        f.write(NEW_CONTENT)
        f.flush()
    ack("new")


def s3_save(root):
    """S3: write temp file, flush, replace, no fsync, then ack."""
    dirpath = os.path.join(root, "d")
    tmp = os.path.join(dirpath, "tmp")
    target = os.path.join(dirpath, "settings")
    with open(tmp, "wb") as f:
        f.write(NEW_CONTENT)
        f.flush()
    os.replace(tmp, target)
    ack("new")


def s4_save(root):
    """S4: write temp file, flush, fsync file, replace, no directory fsync, then ack."""
    dirpath = os.path.join(root, "d")
    tmp = os.path.join(dirpath, "tmp")
    target = os.path.join(dirpath, "settings")
    with open(tmp, "wb") as f:
        f.write(NEW_CONTENT)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)
    ack("new")


def s5_save(root):
    """S5: write temp file, flush, fsync file, replace, fsync directory, then ack."""
    dirpath = os.path.join(root, "d")
    tmp = os.path.join(dirpath, "tmp")
    target = os.path.join(dirpath, "settings")
    with open(tmp, "wb") as f:
        f.write(NEW_CONTENT)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)
    fd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    ack("new")


def s6_save(root):
    """S6: append length-prefixed record (no checksum) in one write, fsync, then ack."""
    target = os.path.join(root, "d", "log")
    frame = _frame_log6(RECORD_1)
    with open(target, "ab") as f:
        f.write(frame)
        f.flush()
        os.fsync(f.fileno())
    ack("new")


def s7_save(root):
    """S7: append length-prefixed CRC32 record in one write, fsync, then ack."""
    target = os.path.join(root, "d", "log")
    frame = _frame_log7(RECORD_1)
    with open(target, "ab") as f:
        f.write(frame)
        f.flush()
        os.fsync(f.fileno())
    ack("new")


def s8_save(root):
    """S8: append length-prefixed CRC32 record in one write, ack before fsync."""
    target = os.path.join(root, "d", "log")
    frame = _frame_log7(RECORD_1)
    with open(target, "ab") as f:
        f.write(frame)
        f.flush()
        ack("new")
        os.fsync(f.fileno())


SAVERS = {
    "S1": s1_save,
    "S2": s2_save,
    "S3": s3_save,
    "S4": s4_save,
    "S5": s5_save,
    "S6": s6_save,
    "S7": s7_save,
    "S8": s8_save,
}
