"""Command-line interface for Blackoutpy: check, demo, and corpus."""

import argparse
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import sys

from blackoutpy.enumerate import DEFAULT_SEED
from blackoutpy.errors import BlackoutpyError, UsageError
from blackoutpy.saver import check_saver


PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GALLERY_PATH = PACKAGE_ROOT / "examples" / "gallery.py"
DEFAULT_GOLDEN_PATH = PACKAGE_ROOT / "tests" / "golden_verdicts.json"
DEMO_OLD = {"theme": "dark", "volume": 3}
DEMO_NEW = {"theme": "light", "volume": 7}
DEMO_TITLE = "Blackoutpy demo: five ways to save a settings file, power cut at every moment"
DEMO_HINT = (
    "Run it on your own save function: python -m blackoutpy check "
    "yourfile.py:save yourfile.py:load --old <json> --new <json>"
)


def _reconfigure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _is_file_spec(left):
    if left.endswith(".py") or "/" in left or "\\" in left or os.sep in left:
        return True
    return bool(os.altsep and os.altsep in left)


def _load_module_from_file(file_text):
    path = Path(file_text)
    if not path.is_file():
        raise UsageError(f"file not found: {file_text} (check the path and try again)")
    resolved = path.resolve()
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
    mod_name = f"_blackoutpy_user_{digest}"
    spec = importlib.util.spec_from_file_location(mod_name, resolved)
    if spec is None or spec.loader is None:
        raise UsageError(f"could not create module loader for {file_text}")
    module = importlib.util.module_from_spec(spec)
    parent = str(resolved.parent)
    saved_path = list(sys.path)
    sys.path.insert(0, parent)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise UsageError(
            f"importing {file_text} raised {type(exc).__name__}: {exc}"
        ) from None
    finally:
        sys.path[:] = saved_path
    return module


def _load_module(left):
    if _is_file_spec(left):
        return _load_module_from_file(left)
    try:
        return importlib.import_module(left)
    except Exception as exc:
        raise UsageError(f"importing {left} raised {type(exc).__name__}: {exc}") from None


def _get_function(module, left, func_name):
    if hasattr(module, func_name):
        target = getattr(module, func_name)
        if callable(target):
            return target
    public = sorted(
        name
        for name, value in vars(module).items()
        if not name.startswith("_") and inspect.isfunction(value)
    )[:5]
    listing = ", ".join(public) if public else "none found"
    raise UsageError(
        f"function {func_name!r} not found in {left}; available public functions: {listing}"
    )


def _check_arity(func, func_name, expected_count, role):
    sig = inspect.signature(func)
    args = (None,) * expected_count
    try:
        sig.bind(*args)
    except TypeError:
        if role == "save":
            raise UsageError(
                f"save function {func_name!r} has the wrong number of parameters; "
                "expected save(path, value) (pass --order value,path if reversed)"
            ) from None
        raise UsageError(
            f"load function {func_name!r} has the wrong number of parameters; "
            "expected load(path)"
        ) from None


def _parse_json_arg(raw, flag):
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise UsageError(f"invalid JSON for {flag}: {raw!r} ({exc.msg})") from None


def _resolve_save_and_load(save_spec, load_spec):
    if ":" not in save_spec:
        raise UsageError(
            f"invalid SAVE specification {save_spec!r}; use FILE.py:function or module:function"
        )
    save_left, save_name = save_spec.rsplit(":", 1)
    save_mod = _load_module(save_left)
    save_fn = _get_function(save_mod, save_left, save_name)

    if ":" in load_spec:
        load_left, load_name = load_spec.rsplit(":", 1)
        load_mod = save_mod if load_left == save_left else _load_module(load_left)
    else:
        load_left, load_name, load_mod = save_left, load_spec, save_mod
    load_fn = _get_function(load_mod, load_left, load_name)

    _check_arity(save_fn, save_name, 2, "save")
    _check_arity(load_fn, load_name, 1, "load")
    return save_fn, load_fn


def _load_gallery(gallery_path):
    if not Path(gallery_path).is_file():
        raise UsageError(f"gallery file not found: {gallery_path}")
    return _load_module_from_file(str(gallery_path))


def _cmd_check(args):
    save_fn, load_fn = _resolve_save_and_load(args.save, args.load)
    old_val = _parse_json_arg(args.old, "--old")
    new_val = _parse_json_arg(args.new, "--new")
    report = check_saver(
        save_fn,
        load_fn,
        old_val,
        new_val,
        order=args.order,
        model=args.model,
        torn=args.torn,
        seed=args.seed,
    )
    sys.stdout.write(report.text)
    if args.out is not None:
        try:
            Path(args.out).write_text(report.text, encoding="utf-8", newline="\n")
        except OSError as exc:
            raise UsageError(f"could not write --out file {args.out!r}: {exc.strerror}") from None
    return report.exit_code


def _cmd_demo(gallery_path):
    gallery = _load_gallery(gallery_path)
    rows = []
    s1_report = None
    for sid in ("S1", "S2", "S3", "S4", "S5"):
        title, save_fn = gallery.GALLERY[sid]
        report = check_saver(save_fn, gallery.load, DEMO_OLD, DEMO_NEW)
        if sid == "S1":
            s1_report = report
        rows.append((
            f"{sid} {title}",
            report.verdicts["ATOMICITY"].text,
            report.verdicts["DURABILITY"].text,
        ))

    name_w = max(len("saver"), max(len(r[0]) for r in rows)) + 2
    atom_w = max(len("atomicity"), max(len(r[1]) for r in rows)) + 2
    lines = [
        DEMO_TITLE,
        "",
        f"  {'saver':<{name_w}}{'atomicity':<{atom_w}}durability",
    ]
    for label, a_text, d_text in rows:
        lines.append(f"  {label:<{name_w}}{a_text:<{atom_w}}{d_text}")
    lines.append("")
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.write(s1_report.text)
    sys.stdout.write(DEMO_HINT + "\n")
    return 0


def _cmd_corpus(gallery_path, golden_path):
    golden_file = Path(golden_path)
    if not golden_file.is_file():
        raise UsageError(f"golden file not found: {golden_path}")
    gallery = _load_gallery(gallery_path)
    golden = json.loads(golden_file.read_text(encoding="utf-8"))
    by_id = {entry["id"]: entry for entry in golden["savers"]}

    matches = 0
    ids = ("S1", "S2", "S3", "S4", "S5")
    for sid in ids:
        _, save_fn = gallery.GALLERY[sid]
        report = check_saver(save_fn, gallery.load, DEMO_OLD, DEMO_NEW)
        a_got = report.verdicts["ATOMICITY"].text
        d_got = report.verdicts["DURABILITY"].text
        expected = by_id[sid]["expected"]
        a_exp = expected["atomicity"]["verdict"]
        d_exp = expected["durability"]["verdict"]
        ok = (a_got == a_exp) and (d_got == d_exp)
        if ok:
            matches += 1
        status = "ok" if ok else "MISMATCH"
        sys.stdout.write(f"{sid}  {a_got} / {d_got}  expected {a_exp} / {d_exp}  {status}\n")

    sys.stdout.write(f"corpus: {matches} of {len(ids)} match\n")
    return 0 if matches == len(ids) else 1


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m blackoutpy",
        description="Check Python file-saving code across simulated power cuts.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Example:\n  python -m blackoutpy demo\n",
    )
    sub = parser.add_subparsers(dest="command")

    p_check = sub.add_parser(
        "check",
        help="Check a save/load pair against simulated power cuts.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Example:\n"
            "  python -m blackoutpy check examples/gallery.py:s1_save load "
            "--old '{\"k\": 1}' --new '{\"k\": 2}'\n"
        ),
    )
    p_check.add_argument("save", metavar="SAVE", help="FILE.py:function or module:function.")
    p_check.add_argument("load", metavar="LOAD", help="FILE.py:function, module:function, or function.")
    p_check.add_argument("--old", required=True, metavar="JSON", help="Initial value as JSON.")
    p_check.add_argument("--new", required=True, metavar="JSON", help="New value as JSON.")
    p_check.add_argument(
        "--order",
        choices=("path,value", "value,path"),
        default=None,
        help="Override detected save() parameter order.",
    )
    p_check.add_argument(
        "--model",
        choices=("strict", "relaxed", "both"),
        default="both",
        help="Persistence model to check (default: both).",
    )
    p_check.add_argument("--torn", action="store_true", help="Enable torn 512-byte sector writes.")
    p_check.add_argument("--seed", type=int, default=DEFAULT_SEED, help="RNG seed for sampling.")
    p_check.add_argument("--out", default=None, metavar="FILE", help="Also write the report to FILE.")

    sub.add_parser(
        "demo",
        help="Run the five gallery savers and show S1's failing timeline.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Example:\n  python -m blackoutpy demo\n",
    )

    sub.add_parser(
        "corpus",
        help="Compare the five gallery savers against tests/golden_verdicts.json.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Example:\n  python -m blackoutpy corpus\n",
    )
    return parser


def main(argv=None, *, gallery_path=None, golden_path=None, _demo_runner=None):
    """Run the Blackoutpy CLI and return exit code 0, 1, or 2."""
    _reconfigure_stdio()
    parser = _build_parser()
    raw_args = sys.argv[1:] if argv is None else list(argv)
    if not raw_args:
        parser.print_usage(sys.stderr)
        return 2
    args = parser.parse_args(raw_args)

    gal_path = DEFAULT_GALLERY_PATH if gallery_path is None else gallery_path
    gold_path = DEFAULT_GOLDEN_PATH if golden_path is None else golden_path

    try:
        if args.command == "check":
            return _cmd_check(args)
        if args.command == "demo":
            return _demo_runner() if _demo_runner is not None else _cmd_demo(gal_path)
        if args.command == "corpus":
            return _cmd_corpus(gal_path, gold_path)
        parser.print_usage(sys.stderr)
        return 2
    except BlackoutpyError as exc:
        sys.stderr.write(f"blackoutpy: error: {exc}\n")
        return exc.exit_code
    except Exception as exc:
        if os.environ.get("BLACKOUTPY_DEBUG") == "1":
            raise
        sys.stderr.write(f"blackoutpy: internal error: {type(exc).__name__}: {exc}\n")
        return 2
