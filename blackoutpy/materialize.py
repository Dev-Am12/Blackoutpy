"""Write failing crash-world disk trees and TIMELINE.txt files to a real folder."""

import ntpath
import os

from blackoutpy.errors import UsageError
from blackoutpy.model import dir_exists
from blackoutpy.report import sanitize_text
from blackoutpy.worlds import apply_world


def _validate_rel_parts(parent, name):
    """Validate a virtual (parent, name) pair and return safe path segments."""
    if not isinstance(parent, str) or not isinstance(name, str):
        raise UsageError(f"materialize: refusing non-string path {(parent, name)!r}")
    rel = name if parent == "" else f"{parent}/{name}"
    if (
        not rel
        or rel.startswith(("/", "\\"))
        or ntpath.splitdrive(rel)[0]
        or "\\" in rel
    ):
        raise UsageError(f"materialize: refusing unsafe path {rel!r} from operation log")
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise UsageError(f"materialize: refusing unsafe path {rel!r} from operation log")
    return parts


def validate_materialize_dir(target_dir):
    """Ensure target_dir does not exist or is an empty directory."""
    target = os.fspath(target_dir)
    if not os.path.exists(target):
        return target
    if not os.path.isdir(target):
        raise UsageError(
            f"materialize: {target} is not a directory; choose an empty or new folder"
        )
    try:
        entries = os.listdir(target)
    except OSError as exc:
        raise UsageError(
            f"materialize: could not inspect {target}: {exc.strerror or exc}"
        ) from None
    if entries:
        raise UsageError(
            f"materialize: {target} is not empty; choose an empty or new folder"
        )
    return target


def _inode_bytes(inodes, inode):
    data, size = inodes.get(inode, (b"", 0))
    if len(data) >= size:
        return bytes(data[:size])
    return bytes(data) + b"\x00" * (size - len(data))


def _write_world_tree(dest_dir, log, world, timeline_text):
    """Rebuild the full persisted tree of world under dest_dir plus TIMELINE.txt."""
    entries, inodes = apply_world(log, world)
    os.makedirs(dest_dir, exist_ok=True)
    sorted_entries = sorted(entries.items(), key=lambda kv: kv[0])

    for (parent, name), target in sorted_entries:
        if isinstance(target, int) or not dir_exists(entries, parent):
            continue
        parts = _validate_rel_parts(parent, name)
        os.makedirs(os.path.join(dest_dir, *parts), exist_ok=True)

    for (parent, name), target in sorted_entries:
        if not isinstance(target, int) or not dir_exists(entries, parent):
            continue
        parts = _validate_rel_parts(parent, name)
        full_path = os.path.join(dest_dir, *parts)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "wb") as fh:
            fh.write(_inode_bytes(inodes, target))

    timeline_path = os.path.join(dest_dir, "TIMELINE.txt")
    with open(timeline_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(timeline_text)


def materialize_report(target_dir, report):
    """Materialize every failing property world in report under target_dir."""
    target = validate_materialize_dir(target_dir)
    if not report.failing_worlds:
        return False
    try:
        os.makedirs(target, exist_ok=True)
        for prop_name, log, world, timeline_text in report.failing_worlds:
            dest_dir = os.path.join(target, prop_name.lower())
            _write_world_tree(dest_dir, log, world, timeline_text)
    except UsageError:
        raise
    except OSError as exc:
        raise UsageError(
            f"materialize: could not write to {sanitize_text(target)}: {sanitize_text(exc.strerror or exc)}"
        ) from None
    return True
