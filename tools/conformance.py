"""Differential conformance harness comparing Blackoutpy against the real filesystem."""

import argparse
import errno
import json
import os
from pathlib import Path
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
    known_hits = []
    unexpected = []

    for prog_idx in range(programs):
        steps, excluded = cp.generate_program(rng, is_windows=is_windows)
        total_steps += len(steps)
        excluded_steps += excluded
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

    return {
        "programs": programs,
        "steps": total_steps,
        "outcomes_compared": outcomes_compared,
        "seed": seed,
        "platform": platform_name,
        "excluded_steps": excluded_steps,
        "known_divergences_hit": known_hits,
        "unexpected_divergences": unexpected,
    }


def _format_summary(summary):
    lines = [
        f"conformance: {summary['programs']} programs, {summary['steps']} steps, "
        f"{summary['outcomes_compared']} outcomes compared, "
        f"{len(summary['known_divergences_hit'])} known divergences, "
        f"{len(summary['unexpected_divergences'])} unexpected divergences",
        f"platform: {summary['platform']}; steps excluded by platform: {summary['excluded_steps']}",
    ]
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
