"""Differential conformance harness comparing Blackoutpy against the real filesystem."""

import argparse
import errno
import json
import os
from pathlib import Path
import platform
import random
import sys


REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import conformance_programs as cp  # noqa: E402


DEFAULT_PROGRAMS = 300
DEFAULT_SEED = 20261219

def _is_ebadf_outcome(outcome):
    return (
        len(outcome) == 3
        and outcome[0] == "error"
        and outcome[1] == "OSError"
        and outcome[2] == errno.EBADF
    )


def _open_flags_for_fd(shrunk_program, fd_slot):
    for step in reversed(shrunk_program):
        if step.get("op") == "os_open" and step.get("fd") == fd_slot:
            return set(step.get("flags", ()))
    return set()


def _match_win_read_zero_wronly(divergence, shrunk_program, platform_name):
    step = divergence.get("step") or {}
    flags = _open_flags_for_fd(shrunk_program, step.get("fd"))
    return (
        platform_name == "nt"
        and divergence["kind"] == "step"
        and step.get("op") == "os_read"
        and step.get("n") == 0
        and "O_WRONLY" in flags
        and divergence["real"] == ["ok", {"hex": ""}]
        and _is_ebadf_outcome(divergence["sim"])
    )


def _match_win_write_empty_rdonly(divergence, shrunk_program, platform_name):
    step = divergence.get("step") or {}
    flags = _open_flags_for_fd(shrunk_program, step.get("fd"))
    return (
        platform_name == "nt"
        and divergence["kind"] == "step"
        and step.get("op") == "os_write"
        and step.get("data") == {"hex": ""}
        and "O_RDONLY" in flags
        and divergence["real"] == ["ok", 0]
        and _is_ebadf_outcome(divergence["sim"])
    )


def _match_win_fsync_rdonly(divergence, shrunk_program, platform_name):
    step = divergence.get("step") or {}
    flags = _open_flags_for_fd(shrunk_program, step.get("fd"))
    return (
        platform_name == "nt"
        and divergence["kind"] == "step"
        and step.get("op") == "os_fsync"
        and "O_RDONLY" in flags
        and _is_ebadf_outcome(divergence["real"])
        and divergence["sim"] == ["ok", None]
    )


def _match_win_ftruncate_same_size_rdonly(divergence, shrunk_program, platform_name):
    step = divergence.get("step") or {}
    flags = _open_flags_for_fd(shrunk_program, step.get("fd"))
    sim = divergence["sim"]
    return (
        platform_name == "nt"
        and divergence["kind"] == "step"
        and step.get("op") == "os_ftruncate"
        and "O_RDONLY" in flags
        and divergence["real"] == ["ok", None]
        and len(sim) == 3
        and sim[0] == "error"
        and sim[1] == "PermissionError"
        and sim[2] == errno.EACCES
    )


def _open_paths_in_program(shrunk_program, before_index=None):
    open_streams = {}
    open_fds = {}
    limit = len(shrunk_program) if before_index is None else before_index
    for step in shrunk_program[:limit]:
        op = step.get("op")
        if op == "open":
            open_streams[step["slot"]] = step["path"]
        elif op == "close":
            open_streams.pop(step["slot"], None)
        elif op == "os_open":
            open_fds[step["fd"]] = step["path"]
        elif op == "os_close":
            open_fds.pop(step["fd"], None)
    return set(open_streams.values()) | set(open_fds.values())


def _match_win_rename_file_onto_dir(divergence, _shrunk_program, platform_name):
    step = divergence.get("step") or {}
    real, sim = divergence["real"], divergence["sim"]
    return (
        platform_name == "nt"
        and divergence["kind"] == "step"
        and step.get("op") == "rename"
        and step.get("dst") in cp.DIR_NAMES
        and real == ["error", "FileExistsError", errno.EEXIST]
        and sim == ["error", "IsADirectoryError", errno.EISDIR]
    )


def _match_win_replace_file_onto_dir(divergence, _shrunk_program, platform_name):
    step = divergence.get("step") or {}
    real, sim = divergence["real"], divergence["sim"]
    return (
        platform_name == "nt"
        and divergence["kind"] == "step"
        and step.get("op") == "replace"
        and step.get("dst") in cp.DIR_NAMES
        and real == ["error", "PermissionError", errno.EACCES]
        and sim == ["error", "IsADirectoryError", errno.EISDIR]
    )


def _match_win_scandir_cached_size(divergence, shrunk_program, platform_name):
    step = divergence.get("step") or {}
    if platform_name != "nt" or divergence["kind"] != "step" or step.get("op") != "scandir":
        return False
    real, sim = divergence["real"], divergence["sim"]
    if real[0] != "ok" or sim[0] != "ok" or len(real[1]) != len(sim[1]):
        return False
    open_paths = _open_paths_in_program(shrunk_program, before_index=divergence.get("step_index"))
    base = step.get("path", "")
    saw_diff = False
    for r_entry, s_entry in zip(real[1], sim[1]):
        if r_entry[:3] != s_entry[:3]:
            return False
        if r_entry[3] != s_entry[3]:
            rel = r_entry[0] if base == "" else f"{base}/{r_entry[0]}"
            if not r_entry[2] or rel not in open_paths:
                return False
            saw_diff = True
    return saw_diff


# Named divergences that are documented and expected on specific platforms.
# Each entry maps a name to (description, predicate(divergence, shrunk_program, platform)).
KNOWN_DIVERGENCES = {
    "win_os_read_zero_on_wronly": (
        "On Windows, CRT _read(fd, buf, 0) returns b'' on an O_WRONLY descriptor; "
        "the POSIX-style simulator raises EBADF.",
        _match_win_read_zero_wronly,
    ),
    "win_os_write_empty_on_rdonly": (
        "On Windows, CRT _write(fd, buf, 0) returns 0 on an O_RDONLY descriptor; "
        "the POSIX-style simulator raises EBADF.",
        _match_win_write_empty_rdonly,
    ),
    "win_os_fsync_on_rdonly": (
        "On Windows, CRT _commit(fd) raises EBADF on an O_RDONLY descriptor; "
        "the POSIX-style simulator succeeds as POSIX fsync() does.",
        _match_win_fsync_rdonly,
    ),
    "win_os_ftruncate_same_size_on_rdonly": (
        "On Windows, CRT _chsize_s(fd, len) returns 0 on an O_RDONLY descriptor when "
        "len equals the current file size; the POSIX-style simulator raises EACCES.",
        _match_win_ftruncate_same_size_rdonly,
    ),
    "win_scandir_cached_stat_size": (
        "On Windows NTFS, DirEntry.stat().st_size returns a stale cached directory-entry "
        "size for an open modified file until os.stat or close refreshes it; the "
        "POSIX-style simulator returns the live volatile size.",
        _match_win_scandir_cached_size,
    ),
    "win_rename_file_onto_dir": (
        "On Windows, os.rename(file, existing_dir) raises FileExistsError (EEXIST); "
        "the POSIX-style simulator raises IsADirectoryError (EISDIR).",
        _match_win_rename_file_onto_dir,
    ),
    "win_replace_file_onto_dir": (
        "On Windows, os.replace(file, existing_dir) raises PermissionError (EACCES); "
        "the POSIX-style simulator raises IsADirectoryError (EISDIR).",
        _match_win_replace_file_onto_dir,
    ),
}


def _match_known(divergence, shrunk_program, platform_name):
    for name, (_, predicate) in KNOWN_DIVERGENCES.items():
        if predicate(divergence, shrunk_program, platform_name):
            return name
    return None


def run_conformance(*, programs=DEFAULT_PROGRAMS, seed=DEFAULT_SEED, stop_on_unexpected=False):
    """Run seeded differential conformance programs and return a JSON-ready summary dict."""
    rng = random.Random(seed)
    platform_name = os.name
    is_windows = platform_name == "nt"
    total_steps = 0
    outcomes_compared = 0
    excluded_steps = 0
    step_counts = {}
    known_hits = []
    unexpected = []

    for prog_idx in range(programs):
        steps, excluded = cp.generate_program(rng, is_windows=is_windows)
        total_steps += len(steps)
        excluded_steps += excluded
        for st in steps:
            step_counts[st["op"]] = step_counts.get(st["op"], 0) + 1
        compared, div = cp.compare_program(steps)
        outcomes_compared += compared
        if div is None:
            continue
        known_initial = _match_known(div, steps, platform_name)
        keep_fn = (
            (lambda d, cand: _match_known(d, cand, platform_name) is None)
            if known_initial is None
            else None
        )
        shrunk = cp.shrink_program(steps, is_windows=is_windows, keep_divergence=keep_fn)
        _, shrunk_div = cp.compare_program(shrunk)
        record = {
            "program_index": prog_idx,
            "divergence": div if shrunk_div is None else shrunk_div,
            "shrunk_program": shrunk,
            "original_length": len(steps),
        }
        known_name = _match_known(record["divergence"], shrunk, platform_name)
        if known_name is not None:
            record["known_as"] = known_name
            known_hits.append(record)
        else:
            unexpected.append(record)
            if stop_on_unexpected:
                break

    known_counts = {}
    for item in known_hits:
        name = item["known_as"]
        known_counts[name] = known_counts.get(name, 0) + 1
    return {
        "programs": programs,
        "steps": total_steps,
        "outcomes_compared": outcomes_compared,
        "seed": seed,
        "platform": platform_name,
        "python_version": platform.python_version(),
        "excluded_steps": excluded_steps,
        "step_counts": dict(sorted(step_counts.items())),
        "known_divergences": dict(sorted(known_counts.items())),
        "known_divergences_hit": known_hits,
        "unexpected_divergences": unexpected,
    }


def _format_summary(summary):
    plat = summary["platform"]
    excl_note = " (includes POSIX-only os_pread, os_pwrite)" if plat == "nt" else ""
    lines = [
        f"conformance: {summary['programs']} programs, {summary['steps']} steps, "
        f"{summary['outcomes_compared']} outcomes compared, "
        f"{len(summary['known_divergences_hit'])} known divergences, "
        f"{len(summary['unexpected_divergences'])} unexpected divergences",
        f"platform: {plat}; steps excluded by platform: {summary['excluded_steps']}{excl_note}",
    ]
    counts = summary.get("step_counts") or {}
    tracked = ", ".join(
        f"{k}={counts.get(k, 0)}"
        for k in (
            "os_truncate", "os_ftruncate", "os_pread", "os_pwrite",
            "scandir", "walk", "isdir", "isfile",
        )
    )
    lines.append(f"tracked kinds: {tracked}")
    for item in summary["known_divergences_hit"]:
        lines.append(
            f"KNOWN [{item['known_as']}] program {item['program_index']}: "
            f"kind={item['divergence']['kind']} shrunk={len(item['shrunk_program'])} steps"
        )
    for item in summary["unexpected_divergences"]:
        div = item["divergence"]
        lines.append(
            f"DIVERGENCE program {item['program_index']}: "
            f"kind={div['kind']} step={div['step_index']} "
            f"shrunk={len(item['shrunk_program'])} steps"
        )
        lines.append(f"  real: {json.dumps(div['real'], sort_keys=True)}")
        lines.append(f"  sim:  {json.dumps(div['sim'], sort_keys=True)}")
        lines.append(f"  prog: {json.dumps(item['shrunk_program'], sort_keys=True)}")
    return "\n".join(lines)


def _build_parser():
    parser = argparse.ArgumentParser(
        description="Compare Blackoutpy simulation against the real filesystem."
    )
    parser.add_argument("--programs", type=int, default=DEFAULT_PROGRAMS, help="number of programs")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="RNG seed")
    parser.add_argument("--out", default=None, help="write JSON summary to FILE (UTF-8, LF)")
    return parser


def main(argv=None):
    """CLI entry point for tools/conformance.py."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    if args.programs < 1:
        sys.stderr.write("conformance: error: --programs must be >= 1\n")
        return 2
    try:
        summary = run_conformance(programs=args.programs, seed=args.seed)
        if args.out is not None:
            out_path = Path(args.out)
            payload = json.dumps(summary, indent=2, sort_keys=True) + "\n"
            with out_path.open("w", encoding="utf-8", newline="\n") as fh:
                fh.write(payload)
    except Exception as exc:
        sys.stderr.write(f"conformance: error: {type(exc).__name__}: {exc}\n")
        return 2
    sys.stdout.write(_format_summary(summary) + "\n")
    return 1 if summary["unexpected_divergences"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
