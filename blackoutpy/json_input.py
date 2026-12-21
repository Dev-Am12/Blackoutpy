"""Iterative JSON nesting-depth validation, bounded file reads, and parsing for CLI inputs."""

import json
import os
from pathlib import Path
import stat

from blackoutpy.errors import UsageError
from blackoutpy.vfs import MAX_FILE_SIZE


MAX_JSON_NESTING = 128


def check_json_nesting(raw, max_depth=MAX_JSON_NESTING):
    """Verify iteratively that JSON container nesting ({} and []) stays within max_depth."""
    depth = 0
    in_string = False
    escaped = False
    for ch in raw:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
            if depth > max_depth:
                raise ValueError(f"JSON nesting depth exceeds maximum of {max_depth}")
        elif ch in "}]" and depth > 0:
            depth -= 1


def read_json_file(file_path, file_flag, max_size=None):
    """Read a regular UTF-8 JSON file bounded by max_size (default MAX_FILE_SIZE)."""
    limit = MAX_FILE_SIZE if max_size is None else max_size
    path = Path(file_path)
    try:
        st = os.stat(path)
    except OSError as exc:
        raise UsageError(f"could not read {file_flag} file {file_path!r}: {exc.strerror}") from None
    if not stat.S_ISREG(st.st_mode):
        raise UsageError(f"{file_flag} file {file_path!r} is not a regular file")
    if st.st_size > limit:
        raise UsageError(
            f"{file_flag} file {file_path!r} exceeds maximum file size ({st.st_size} > {limit} bytes)"
        )
    try:
        with open(path, "rb") as fh:
            fst = os.fstat(fh.fileno())
            if not stat.S_ISREG(fst.st_mode):
                raise UsageError(f"{file_flag} file {file_path!r} is not a regular file")
            data = fh.read(limit + 1)
    except OSError as exc:
        raise UsageError(f"could not read {file_flag} file {file_path!r}: {exc.strerror}") from None
    if len(data) > limit:
        raise UsageError(
            f"{file_flag} file {file_path!r} exceeds maximum file size ({len(data)} > {limit} bytes)"
        )
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UsageError(f"could not decode {file_flag} file {file_path!r} as UTF-8: {exc.reason}") from None


def parse_json_text(raw, *, error_prefix, max_depth=MAX_JSON_NESTING):
    """Validate nesting depth and parse raw JSON, raising UsageError on invalid input."""
    try:
        check_json_nesting(raw, max_depth=max_depth)
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        detail = getattr(exc, "msg", exc)
        raise UsageError(f"{error_prefix} ({detail})") from None


def load_json_value(raw, file_path, flag, file_flag):
    """Load and validate a CLI JSON value from either an inline option or a bounded file."""
    if raw is not None:
        return parse_json_text(raw, error_prefix=f"invalid JSON for {flag}: {raw!r}")
    text = read_json_file(file_path, file_flag)
    return parse_json_text(text, error_prefix=f"invalid JSON in {file_flag} file {file_path!r}")
