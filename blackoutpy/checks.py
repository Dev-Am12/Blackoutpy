"""Built-in check(root, acked) factories returning True on pass or a failure message string."""

import json
import os


def _resolve(root, path):
    if os.path.isabs(path):
        return path
    return os.path.join(root, path)


def _read_bytes(full_path):
    with open(full_path, "rb") as fh:
        return fh.read()


def old_or_new(path, old, new, *, loader=None):
    """Return a check passing when path exists and holds old or new.

    Args:
        path: Path relative to the virtual root (or absolute inside it).
        old: Expected value before the save completes.
        new: Expected value after the save completes.
        loader: Optional callable ``loader(full_path) -> value``. When omitted,
            raw file bytes are compared directly.
    """
    def _check(root, _acked):
        full_path = _resolve(root, path)
        try:
            value = _read_bytes(full_path) if loader is None else loader(full_path)
        except FileNotFoundError:
            return f"{path!r} is missing"
        except Exception as exc:
            return f"reading {path!r} raised {type(exc).__name__}: {exc}"
        if value == old or value == new:
            return True
        return f"{path!r} holds {value!r}, which is neither old nor new"

    return _check


def valid_json(path, *, encoding="utf-8"):
    """Return a check passing when path exists and decodes as valid JSON.

    Args:
        path: Path relative to the virtual root (or absolute inside it).
        encoding: Text encoding used to decode the file before ``json.loads``.
    """
    def _check(root, _acked):
        full_path = _resolve(root, path)
        try:
            raw = _read_bytes(full_path)
        except FileNotFoundError:
            return f"{path!r} is missing"
        try:
            text = raw.decode(encoding)
            json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return f"{path!r} is not valid JSON: {type(exc).__name__}: {exc}"
        return True

    return _check


def is_prefix_of(path, reader, records, *, min_len=0):
    """Return a check passing when reader(path) recovers a prefix of records.

    Args:
        path: Path relative to the virtual root (or absolute inside it).
        reader: Callable ``reader(full_path) -> list`` recovering log records.
        records: Full ordered sequence of expected records.
        min_len: Minimum acceptable prefix length (default 0).
    """
    expected = list(records)

    def _check(root, _acked):
        full_path = _resolve(root, path)
        try:
            recovered = reader(full_path)
        except FileNotFoundError:
            recovered = []
        except Exception as exc:
            return f"reader({path!r}) raised {type(exc).__name__}: {exc}"
        if not isinstance(recovered, (list, tuple)):
            return f"reader({path!r}) returned {type(recovered).__name__}, expected list"
        got = list(recovered)
        if len(got) < min_len or len(got) > len(expected):
            return f"{path!r} recovered {len(got)} records (expected {min_len}..{len(expected)})"
        if got != expected[: len(got)]:
            return f"{path!r} recovered records that are not a prefix of the expected log"
        return True

    return _check


def records_acked(path, reader, records, *, ack_tokens=None):
    """Return a durability check enforcing every record acknowledged so far.

    Args:
        path: Path relative to the virtual root (or absolute inside it).
        reader: Callable ``reader(full_path) -> list`` recovering log records.
        records: Full ordered sequence of expected records.
        ack_tokens: Optional mapping ``{token: required_record_count}``. When
            omitted, any non-empty ``acked`` set requires all ``records``.
    """
    expected = list(records)

    def _check(root, acked):
        if not acked:
            return True
        if ack_tokens is None:
            needed = len(expected)
        else:
            needed = max((ack_tokens[tok] for tok in acked if tok in ack_tokens), default=0)
            if needed == 0:
                return True
        full_path = _resolve(root, path)
        try:
            recovered = reader(full_path)
        except FileNotFoundError:
            recovered = []
        except Exception as exc:
            return f"reader({path!r}) raised {type(exc).__name__}: {exc}"
        if not isinstance(recovered, (list, tuple)):
            return f"reader({path!r}) returned {type(recovered).__name__}, expected list"
        got = list(recovered)
        if len(got) < needed or got[:needed] != expected[:needed]:
            return (
                f"acknowledged state requires the first {needed} records in {path!r}, "
                f"but recovered {len(got)}"
            )
        return True

    return _check


def no_zero_filled_tail(path, *, min_run=1):
    """Return a check passing when path exists and has no trailing zero run of min_run+.

    Args:
        path: Path relative to the virtual root (or absolute inside it).
        min_run: Minimum consecutive trailing NUL bytes treated as a violation.
    """
    if min_run < 1:
        raise ValueError(f"min_run must be >= 1, got {min_run!r}")
    needle = b"\x00" * min_run

    def _check(root, _acked):
        full_path = _resolve(root, path)
        try:
            raw = _read_bytes(full_path)
        except FileNotFoundError:
            return f"{path!r} is missing"
        if raw.endswith(needle):
            return f"{path!r} ends with a zero-filled tail of at least {min_run} byte(s)"
        return True

    return _check
