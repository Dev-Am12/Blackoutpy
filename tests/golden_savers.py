"""Real Python byte-saver functions S1 to S5 matching tests/golden_verdicts.json."""

import os

from blackoutpy import ack


OLD_CONTENT = b"OLD"
NEW_CONTENT = b"NEW"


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


SAVERS = {
    "S1": s1_save,
    "S2": s2_save,
    "S3": s3_save,
    "S4": s4_save,
    "S5": s5_save,
}
