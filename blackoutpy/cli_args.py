"""Argument-parser builders for the Blackoutpy command-line interface."""

import argparse

from blackoutpy.enumerate import DEFAULT_SEED
from blackoutpy.errors import UsageError
from blackoutpy.limits import DEFAULT_WORKLOAD_TIMEOUT


MAX_SEED = (1 << 64) - 1
_POWERSHELL_SPLIT_HINT = (
    "the shell may have split your JSON; on PowerShell use single quotes around it "
    "(see JUDGES.md) or use --old-file and --new-file"
)


def _parse_seed(raw):
    """Parse an unsigned 64-bit integer seed without invoking big-int conversion."""
    if not raw or not raw.isascii() or not raw.isdigit():
        raise argparse.ArgumentTypeError(
            f"invalid seed value: {raw!r} (expected an integer between 0 and {MAX_SEED})"
        )
    stripped = raw.lstrip("0") or "0"
    if len(stripped) > 20 or int(stripped) > MAX_SEED:
        raise argparse.ArgumentTypeError(
            f"invalid seed value: {raw!r} (expected an integer between 0 and {MAX_SEED})"
        )
    return int(stripped)


class BlackoutpyParser(argparse.ArgumentParser):
    """ArgumentParser converting parse errors into one-line UsageError messages."""

    def error(self, message):
        clean = " ".join(message.splitlines())
        prefix = "unrecognized arguments:"
        if clean.startswith(prefix):
            leftovers = clean[len(prefix):].split()
            if any("\\" in tok or tok.endswith("}") for tok in leftovers):
                clean = f"{clean}; {_POWERSHELL_SPLIT_HINT}"
        raise UsageError(clean)


def _add_old_new_args(parser):
    old_group = parser.add_mutually_exclusive_group(required=True)
    old_group.add_argument("--old", default=None, metavar="JSON", help="Initial value as JSON.")
    old_group.add_argument(
        "--old-file", default=None, metavar="PATH", help="Read initial JSON value from a UTF-8 file."
    )
    new_group = parser.add_mutually_exclusive_group(required=True)
    new_group.add_argument("--new", default=None, metavar="JSON", help="New value as JSON.")
    new_group.add_argument(
        "--new-file", default=None, metavar="PATH", help="Read new JSON value from a UTF-8 file."
    )


def _add_check_parser(sub):
    p_check = sub.add_parser(
        "check",
        allow_abbrev=False,
        help="Check a save/load pair against simulated power cuts.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Example:\n"
            "  python -m blackoutpy check examples/gallery.py:s1_save load "
            "--old '{\"k\": 1}' --new '{\"k\": 2}'\n"
            "  python -m blackoutpy check examples/gallery.py:s1_save load "
            "--old-file old.json --new-file new.json\n"
        ),
    )
    p_check.add_argument("save", metavar="SAVE", help="FILE.py:function or module:function.")
    p_check.add_argument("load", metavar="LOAD", help="FILE.py:function, module:function, or function.")
    _add_old_new_args(p_check)
    p_check.add_argument(
        "--order", choices=("path,value", "value,path"), metavar="ORDER", default=None,
        help="Parameter order: path,value or value,path.",
    )
    p_check.add_argument(
        "--model", choices=("strict", "relaxed", "both"), default="both",
        help="Persistence model to check (default: both).",
    )
    p_check.add_argument("--torn", action="store_true", help="Enable torn 512-byte sector writes.")
    p_check.add_argument(
        "--fsync-fail", default=None, metavar="N|each",
        help="Inject EIO into file fsync call N (1-based) or each file fsync call in turn.",
    )
    p_check.add_argument(
        "--barriers", action="store_true",
        help="Rank recorded fsync, fdatasync, and directory fsync calls by removing each in turn.",
    )
    p_check.add_argument(
        "--materialize", default=None, metavar="DIR",
        help="Write each failing world's full disk tree and TIMELINE.txt under DIR.",
    )
    p_check.add_argument("--seed", type=_parse_seed, default=DEFAULT_SEED, help="RNG seed for sampling (0 to 2^64-1).")
    p_check.add_argument(
        "--timeout", type=float, default=DEFAULT_WORKLOAD_TIMEOUT, metavar="SECONDS",
        help="Wall-clock limit per workload run (checks get 4x; default: 30).",
    )
    p_check.add_argument(
        "--setup-file", action="append", default=[], metavar="NAME=PATH",
        help="Place PATH's bytes at data/NAME before save(old) runs (repeatable).",
    )
    p_check.add_argument(
        "--emit-test", default=None, metavar="PATH",
        help="Write a standalone unittest file that uses blackoutpy at PATH when a failure is found.",
    )
    p_check.add_argument("--json", action="store_true", help="Emit one JSON object on stdout.")
    p_check.add_argument("--out", default=None, metavar="FILE", help="Also write the report to FILE.")


def _add_replay_parser(sub):
    p_replay = sub.add_parser(
        "replay",
        allow_abbrev=False,
        help="Reproduce a failing world from a bp1 replay token.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Example:\n"
            "  python -m blackoutpy replay <token> examples/gallery.py:s1_save load "
            "--old '{\"k\": 1}' --new '{\"k\": 2}'\n"
        ),
    )
    p_replay.add_argument("token", metavar="TOKEN", help="Replay token starting with bp1.")
    p_replay.add_argument("save", metavar="SAVE", help="FILE.py:function or module:function.")
    p_replay.add_argument("load", metavar="LOAD", help="FILE.py:function, module:function, or function.")
    _add_old_new_args(p_replay)
    p_replay.add_argument(
        "--order", choices=("path,value", "value,path"), default=None,
        help="Override detected save() parameter order.",
    )
    p_replay.add_argument(
        "--timeout", type=float, default=DEFAULT_WORKLOAD_TIMEOUT, metavar="SECONDS",
        help="Wall-clock limit per workload run (checks get 4x; default: 30).",
    )
    p_replay.add_argument(
        "--setup-file", action="append", default=[], metavar="NAME=PATH",
        help="Place PATH's bytes at data/NAME before save(old) runs (repeatable).",
    )
    p_replay.add_argument("--json", action="store_true", help="Emit one JSON object on stdout.")
    p_replay.add_argument("--out", default=None, metavar="FILE", help="Also write the output to FILE.")


def _add_demo_parser(sub):
    sub.add_parser(
        "demo",
        allow_abbrev=False,
        help="Run the five gallery savers and show S1's failing timeline.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Example:\n  python -m blackoutpy demo\n",
    )


def _add_corpus_parser(sub):
    sub.add_parser(
        "corpus",
        allow_abbrev=False,
        help="Compare all golden gallery savers against tests/golden_verdicts.json.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Example:\n  python -m blackoutpy corpus\n",
    )


def build_parser():
    """Build and return the top-level Blackoutpy argument parser."""
    parser = BlackoutpyParser(
        prog="python -m blackoutpy",
        allow_abbrev=False,
        description="Check Python file-saving code across simulated power cuts.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Example:\n  python -m blackoutpy demo\n",
    )
    sub = parser.add_subparsers(dest="command", parser_class=BlackoutpyParser)
    _add_check_parser(sub)
    _add_replay_parser(sub)
    _add_demo_parser(sub)
    _add_corpus_parser(sub)
    return parser
