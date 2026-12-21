"""Iterative JSON nesting-depth validation and parsing for CLI input options."""

import json

from blackoutpy.errors import UsageError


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


def parse_json_text(raw, *, error_prefix, max_depth=MAX_JSON_NESTING):
    """Validate nesting depth and parse raw JSON, raising UsageError on invalid input."""
    try:
        check_json_nesting(raw, max_depth=max_depth)
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        detail = getattr(exc, "msg", exc)
        raise UsageError(f"{error_prefix} ({detail})") from None
