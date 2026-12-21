"""Command-line interface for Blackoutpy: check, demo, and corpus."""

import errno
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import stat
import sys

from blackoutpy import emit, jsonout
from blackoutpy.cli_args import build_parser
from blackoutpy.errors import EQUAL_OLD_NEW_MSG, BlackoutpyError, UsageError
from blackoutpy.explore import explore
from blackoutpy.faults import parse_fsync_fail
from blackoutpy.json_input import load_json_value as _load_json_value
from blackoutpy.limits import validate_timeout
from blackoutpy.replay import replay
from blackoutpy.report import sanitize_text
from blackoutpy.saver import check_saver, validate_setup_name
from blackoutpy.vfs import MAX_FILE_SIZE, MAX_TOTAL_WRITTEN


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
    had_prev = mod_name in sys.modules
    prev_mod = sys.modules.get(mod_name)
    # Register in sys.modules so blackoutpy.sweep finds module globals for alias rebinding.
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        if had_prev:
            sys.modules[mod_name] = prev_mod
        else:
            sys.modules.pop(mod_name, None)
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


def _split_spec(spec):
    if ":" not in spec:
        return None
    left, name = spec.rsplit(":", 1)
    # A Windows drive-letter colon (e.g. C:\path\file.py) leaves path separators in name.
    if not left or not name or "\\" in name or "/" in name or (os.altsep and os.altsep in name):
        return None
    return left, name


def _resolve_save_and_load(save_spec, load_spec):
    parts = _split_spec(save_spec)
    if parts is None:
        raise UsageError(
            f"invalid SAVE specification {save_spec!r}; use FILE.py:function or module:function"
        )
    save_left, save_name = parts
    save_mod = _load_module(save_left)
    save_fn = _get_function(save_mod, save_left, save_name)

    load_parts = _split_spec(load_spec)
    if load_parts is not None:
        load_left, load_name = load_parts
        load_mod = save_mod if load_left == save_left else _load_module(load_left)
    elif "\\" in load_spec or "/" in load_spec or load_spec.endswith(".py"):
        raise UsageError(
            f"invalid LOAD specification {load_spec!r}; use FILE.py:function, module:function, or function"
        )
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


def _write_json_stdout(text):
    buf = getattr(sys.stdout, "buffer", None)
    if buf is not None:
        buf.write(text.encode("ascii"))
        buf.flush()
    else:
        sys.stdout.write(text)
        sys.stdout.flush()


def _handle_stdout_oserror(exc, pipe_rc):
    # Redirect fd 1 to devnull so interpreter-shutdown flush cannot fail with exit 120.
    _silence_broken_pipe()
    if _is_broken_pipe(exc):
        return pipe_rc
    sys.stderr.write(f"blackoutpy: error: could not write output: {sanitize_text(exc.strerror or exc)}\n")
    return 2


def _emit_error_json(safe_msg, exit_code):
    try:
        _write_json_stdout(jsonout.format_error(safe_msg, exit_code=exit_code))
    except OSError as exc:
        _handle_stdout_oserror(exc, exit_code)


def _write_report_output(report, args, *, extra_line=None):
    output = jsonout.format_report(report) if args.json else report.text + (f"{extra_line}\n" if extra_line else "")
    if args.out is not None:
        try:
            Path(args.out).write_text(output, encoding="utf-8", newline="\n")
        except OSError as exc:
            raise UsageError(f"could not write --out file {args.out!r}: {exc.strerror}") from None
    try:
        if args.json:
            _write_json_stdout(output)
            if extra_line:
                sys.stderr.write(f"{extra_line}\n")
        else:
            sys.stdout.write(output)
            sys.stdout.flush()
    except OSError as exc:
        return _handle_stdout_oserror(exc, 0)
    return report.exit_code


def _load_setup_files(specs):
    if not specs:
        return None
    loaded = {}
    total_bytes = 0
    for spec in specs:
        if "=" not in spec:
            raise UsageError(f"invalid --setup-file {spec!r}; expected NAME=PATH")
        name, raw_path = spec.split("=", 1)
        validate_setup_name(name)
        if name in loaded:
            raise UsageError(f"duplicate --setup-file name {name!r}")
        src = Path(raw_path)
        try:
            st = src.stat()
        except OSError as exc:
            raise UsageError(f"could not read --setup-file {raw_path!r}: {exc.strerror or exc}") from None
        if not stat.S_ISREG(st.st_mode):
            raise UsageError(f"--setup-file {raw_path!r} is not a regular file")
        size = st.st_size
        if size > MAX_FILE_SIZE:
            raise UsageError(f"--setup-file {name!r} exceeds maximum file size ({size} > {MAX_FILE_SIZE} bytes)")
        if total_bytes + size > MAX_TOTAL_WRITTEN:
            raise UsageError(f"--setup-file total size exceeds maximum ({total_bytes + size} > {MAX_TOTAL_WRITTEN} bytes)")
        try:
            data = src.read_bytes()
        except OSError as exc:
            raise UsageError(f"could not read --setup-file {raw_path!r}: {exc.strerror or exc}") from None
        loaded[name] = data
        total_bytes += len(data)
    return loaded


def _cmd_check(args):
    before_user_mods = {k for k in sys.modules if k.startswith("_blackoutpy_user_")}
    try:
        save_fn, load_fn = _resolve_save_and_load(args.save, args.load)
        old_val = _load_json_value(args.old, args.old_file, "--old", "--old-file")
        new_val = _load_json_value(args.new, args.new_file, "--new", "--new-file")
        if old_val == new_val:
            raise UsageError(EQUAL_OLD_NEW_MSG)
        timeout = validate_timeout(args.timeout, flag="--timeout")
        fsync_fail = parse_fsync_fail(args.fsync_fail)
        if args.barriers and fsync_fail is not None:
            raise UsageError("--barriers cannot be combined with --fsync-fail")
        if args.emit_test is not None:
            if args.materialize is not None and Path(args.materialize).resolve() == Path(args.emit_test).resolve():
                raise UsageError(
                    f"--materialize and --emit-test cannot use the same path ({args.emit_test})"
                )
            emit.validate_emit_path(args.emit_test, args.save, args.load)
        setup_files = _load_setup_files(args.setup_file)
        report = check_saver(
            save_fn,
            load_fn,
            old_val,
            new_val,
            order=args.order,
            model=args.model,
            torn=args.torn,
            seed=args.seed,
            timeout=timeout,
            fsync_fail=fsync_fail,
            barriers=args.barriers,
            materialize=args.materialize,
            setup_files=setup_files,
        )
        emit_note = None
        if args.emit_test is not None:
            emit_note = emit.emit_if_failed(
                args.emit_test, report, args.save, args.load,
                old_val=old_val, new_val=new_val, order=args.order,
                model=args.model, torn=args.torn, fsync_fail=fsync_fail,
                seed=args.seed, setup_files=setup_files, timeout=timeout,
            )
    finally:
        for k in list(sys.modules):
            if k.startswith("_blackoutpy_user_") and k not in before_user_mods:
                sys.modules.pop(k, None)
    return _write_report_output(report, args, extra_line=emit_note)


def _cmd_replay(args):
    before_user_mods = {k for k in sys.modules if k.startswith("_blackoutpy_user_")}
    try:
        save_fn, load_fn = _resolve_save_and_load(args.save, args.load)
        old_val = _load_json_value(args.old, args.old_file, "--old", "--old-file")
        new_val = _load_json_value(args.new, args.new_file, "--new", "--new-file")
        if old_val == new_val:
            raise UsageError(EQUAL_OLD_NEW_MSG)
        timeout = validate_timeout(args.timeout, flag="--timeout")
        setup_files = _load_setup_files(args.setup_file)
        report = replay(
            args.token, save_fn, load_fn, old_val, new_val,
            order=args.order, timeout=timeout, setup_files=setup_files,
        )
    finally:
        for k in list(sys.modules):
            if k.startswith("_blackoutpy_user_") and k not in before_user_mods:
                sys.modules.pop(k, None)
    return _write_report_output(report, args)


def _cmd_demo(gallery_path):
    gallery = _load_gallery(gallery_path)
    rows = []
    s1_report = None
    for sid in ("S1", "S2", "S3", "S4", "S5"):
        title, save_fn = gallery.GALLERY[sid]
        report = check_saver(save_fn, gallery.load, DEMO_OLD, DEMO_NEW)
        if sid == "S1":
            s1_report = report
        rows.append((f"{sid} {title}", report.verdicts["ATOMICITY"].text, report.verdicts["DURABILITY"].text))

    name_w = max(len("saver"), max(len(r[0]) for r in rows)) + 2
    atom_w = max(len("atomicity"), max(len(r[1]) for r in rows)) + 2
    lines = [DEMO_TITLE, "", f"  {'saver':<{name_w}}{'atomicity':<{atom_w}}durability"]
    for label, a_text, d_text in rows:
        lines.append(f"  {label:<{name_w}}{a_text:<{atom_w}}{d_text}")
    lines.append("")
    _write_stdout("\n".join(lines) + "\n" + s1_report.text + DEMO_HINT + "\n")
    return 0


def _combine_corpus_verdict(strict_v, relaxed_v):
    if strict_v == "UNSAFE":
        return "UNSAFE"
    if relaxed_v == "UNSAFE":
        return "DEPENDS ON FILESYSTEM"
    return "SAFE"


def _evaluate_corpus_saver(run_one):
    actual = {"atomicity": {}, "durability": {}}
    for torn, suffix in ((False, ""), (True, "_torn")):
        res_s = run_one("strict", torn)
        res_r = run_one("relaxed", torn)
        for prop_key, prop_name in (("atomicity", "ATOMICITY"), ("durability", "DURABILITY")):
            sv = res_s.verdicts[prop_name].status
            rv = res_r.verdicts[prop_name].status
            actual[prop_key][f"strict{suffix}"] = sv
            actual[prop_key][f"relaxed{suffix}"] = rv
            actual[prop_key][f"verdict{suffix}"] = _combine_corpus_verdict(sv, rv)
    return actual


def _diff_golden_columns(actual, expected):
    mismatches = []
    for prop_key in ("atomicity", "durability"):
        for col in ("strict", "relaxed", "strict_torn", "relaxed_torn", "verdict", "verdict_torn"):
            if actual[prop_key][col] != expected[prop_key][col]:
                mismatches.append(f"{prop_key}.{col}")
    return mismatches


def _cmd_corpus(gallery_path, golden_path):
    golden_file = Path(golden_path)
    if not golden_file.is_file():
        raise UsageError(f"golden file not found: {golden_path}")
    gallery = _load_gallery(gallery_path)
    golden = json.loads(golden_file.read_text(encoding="utf-8"))
    by_id = {entry["id"]: entry for entry in golden["savers"]}

    matches = 0
    ids = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9")
    for sid in ids:
        if sid in gallery.GALLERY:
            title, save_fn = gallery.GALLERY[sid]
            actual = _evaluate_corpus_saver(
                lambda model, torn, _fn=save_fn: check_saver(
                    _fn, gallery.load, DEMO_OLD, DEMO_NEW, model=model, torn=torn
                )
            )
        else:
            spec = gallery.LOG_GALLERY[sid]
            title = spec["title"]
            actual = _evaluate_corpus_saver(
                lambda model, torn, _sp=spec: explore(
                    _sp["save"],
                    _sp["checks"],
                    setup=_sp["setup"],
                    model=model,
                    torn=torn,
                    fsync_fail=_sp.get("fsync_fail"),
                )
            )
        mismatches = _diff_golden_columns(actual, by_id[sid]["expected"])
        if not mismatches:
            matches += 1
            _write_stdout(f"{sid}  {title}  match\n")
        else:
            _write_stdout(f"{sid}  {title}  MISMATCH {', '.join(mismatches)}\n")

    _write_stdout(f"corpus: {matches} of {len(ids)} match the golden verdicts\n")
    return 0 if matches == len(ids) else 1


_build_parser = build_parser


def _is_broken_pipe(exc):
    return isinstance(exc, BrokenPipeError) or (os.name == "nt" and isinstance(exc, OSError) and exc.errno == errno.EINVAL)


def _silence_broken_pipe():
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sys.stdout.fileno())
        finally:
            os.close(devnull)
    except Exception:
        pass


class _StdoutWriteError(Exception):
    """Sentinel wrapping an OSError originating from stdout write or flush."""


def _write_stdout(text=None):
    try:
        sys.stdout.flush() if text is None else sys.stdout.write(text)
    except OSError as exc:
        raise _StdoutWriteError(exc) from None


def main(argv=None, *, gallery_path=None, golden_path=None, _demo_runner=None):
    """Run the Blackoutpy CLI and return exit code 0, 1, 2, or 3."""
    _reconfigure_stdio()
    parser = _build_parser()
    raw_args = sys.argv[1:] if argv is None else list(argv)
    if not raw_args:
        parser.print_usage(sys.stderr)
        return 2
    gal_path = DEFAULT_GALLERY_PATH if gallery_path is None else gallery_path
    gold_path = DEFAULT_GOLDEN_PATH if golden_path is None else golden_path
    json_mode = "--json" in raw_args and raw_args[0] in ("check", "replay")

    try:
        args = parser.parse_args(raw_args)
        json_mode = bool(getattr(args, "json", False))
        try:
            if args.command == "check":
                rc = _cmd_check(args)
            elif args.command == "replay":
                rc = _cmd_replay(args)
            elif args.command == "demo":
                rc = _demo_runner() if _demo_runner is not None else _cmd_demo(gal_path)
                _write_stdout()
            elif args.command == "corpus":
                rc = _cmd_corpus(gal_path, gold_path)
                _write_stdout()
            else:
                parser.print_usage(sys.stderr)
                return 2
        except _StdoutWriteError as wrapped:
            return _handle_stdout_oserror(wrapped.args[0], 0)
        except SystemExit as exc:
            # sys.exit(0) in checked code would otherwise end the run looking like a pass.
            raise UsageError(f"the checked code called sys.exit({exc.code!r}); no verdict") from None
        return rc
    except KeyboardInterrupt:
        sys.stderr.write("blackoutpy: interrupted\n")
        return 130
    except BrokenPipeError:
        _silence_broken_pipe()
        return 0
    except BlackoutpyError as exc:
        safe_msg = sanitize_text(exc)
        sys.stderr.write(f"blackoutpy: error: {safe_msg}\n")
        if json_mode:
            _emit_error_json(safe_msg, exc.exit_code)
        return exc.exit_code
    except Exception as exc:
        if _is_broken_pipe(exc):
            _silence_broken_pipe()
            return 0
        if os.environ.get("BLACKOUTPY_DEBUG") == "1":
            raise
        msg = f"internal error: {type(exc).__name__}: {sanitize_text(exc)}"
        sys.stderr.write(f"blackoutpy: {msg}\n")
        if json_mode:
            _emit_error_json(msg, 2)
        return 2
