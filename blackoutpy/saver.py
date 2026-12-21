"""High-level check_saver() runner with argument-order detection and sanity checks."""

from dataclasses import replace as _replace
import inspect
import ntpath
import os

from blackoutpy.enumerate import DEFAULT_MAX_STATES, DEFAULT_SEED
from blackoutpy.errors import (
    EQUAL_OLD_NEW_MSG,
    BlackoutpyError,
    UnsupportedCallError,
    UsageError,
    WorkloadError,
    get_recorded_errors,
    raise_if_swallowed,
)
from blackoutpy.barriers import barrier_report
from blackoutpy.explore import explore_properties
from blackoutpy.faults import parse_fsync_fail
from blackoutpy.limits import (
    DEFAULT_CHECKS_TIMEOUT,
    DEFAULT_WORKLOAD_TIMEOUT,
    TimeLimitError,
    time_limit,
    validate_timeout,
)
from blackoutpy.materialize import materialize_report, validate_materialize_dir
from blackoutpy.observe import ReadTrap
from blackoutpy.report import build_saver_report, shorten
from blackoutpy.verdicts import exit_code_for_verdicts
from blackoutpy.session import ack, activate, run_recorded
from blackoutpy.vfs import MAX_FILE_SIZE, MAX_TOTAL_WRITTEN


_PATH_NAMES = frozenset((
    "path",
    "file",
    "filename",
    "fname",
    "filepath",
    "file_path",
    "fn",
    "target",
    "dest",
    "destination",
))
_VALUE_NAMES = frozenset((
    "value",
    "data",
    "obj",
    "state",
    "settings",
    "config",
    "payload",
    "content",
    "contents",
))
_DISAGREE_TAIL = (
    "the saver and the loader disagree even without a power cut; "
    "check the argument order (order=) and that the values round-trip through load"
)
_IN_PLACE_RETRY_SUFFIX = (
    "; Blackoutpy builds the old state by running save(old) on an empty disk, "
    "then retries with an empty data/state.json already present, and both failed"
)


def _detect_order(save, forced_order):
    params = list(inspect.signature(save).parameters.values())
    params_text = ", ".join(p.name for p in params)
    if forced_order is not None:
        if forced_order not in ("path,value", "value,path"):
            raise UsageError(
                f"invalid order {forced_order!r}; expected 'path,value' or 'value,path'"
            )
        return forced_order, "forced", params_text
    if len(params) >= 2:
        first, second = params[0].name.lower(), params[1].name.lower()
        if first in _PATH_NAMES and second in _VALUE_NAMES:
            return "path,value", "detected", params_text
        if first in _VALUE_NAMES and second in _PATH_NAMES:
            return "value,path", "detected", params_text
    return "path,value", "default", params_text


def _call_save(save, path, value, order):
    if order == "path,value":
        save(path, value)
    else:
        save(value, path)


def _snapshot_vfs(vfs, dpath=""):
    """Collect (dirs, files) from vfs using only public Vfs methods."""
    dirs = []
    files = {}
    for name in vfs.listdir(dpath):
        rel = name if dpath == "" else f"{dpath}/{name}"
        entry = vfs.lookup(rel)
        if entry is None:
            continue
        if entry[0] == "dir":
            dirs.append(rel)
            sub_dirs, sub_files = _snapshot_vfs(vfs, rel)
            dirs.extend(sub_dirs)
            files.update(sub_files)
        else:
            ino = entry[1]
            files[rel] = vfs.read(ino, 0, vfs.size(ino))
    return dirs, files


def _sanity_load(vfs, root, load, expected, label, funcs=(), timeout=DEFAULT_CHECKS_TIMEOUT):
    path = os.path.join(root, "data", "state.json")
    trap = ReadTrap()
    try:
        with activate(vfs, root=root, funcs=(load, *funcs), read_trap=trap):
            try:
                with time_limit(timeout):
                    value = load(path)
            except BaseException as exc:
                raise_if_swallowed(get_recorded_errors(), exc)
                raise
            raise_if_swallowed(get_recorded_errors())
    except BlackoutpyError:
        raise
    except Exception as exc:
        raise UsageError(
            f"load() raised {type(exc).__name__}: {exc} after {label}; {_DISAGREE_TAIL}"
        ) from exc
    if value != expected:
        raise UsageError(
            f"load() returned {shorten(repr(value))} instead of {shorten(repr(expected))} "
            f"after {label}; {_DISAGREE_TAIL}"
        )
    return trap


def _make_atomicity_check(load, old_val, new_val):
    def _check(root, _acked):
        path = os.path.join(root, "data", "state.json")
        try:
            value = load(path)
        except BlackoutpyError:
            raise
        except Exception as exc:
            return f"load() raised {type(exc).__name__}: {exc}"
        if value == old_val or value == new_val:
            return True
        return f"load() returned {shorten(repr(value))}, which is neither the old nor the new value"

    return _check


def _make_durability_check(load, new_val):
    def _check(root, acked):
        if "new" not in acked:
            return True
        path = os.path.join(root, "data", "state.json")
        try:
            value = load(path)
        except BlackoutpyError:
            raise
        except Exception as exc:
            return f"the program had reported success, but load() raised {type(exc).__name__}: {exc}"
        if value == new_val:
            return True
        return f"the program had reported success, but load() returned {shorten(repr(value))}"

    return _check


_VERDICT_SEVERITY = {
    "SAFE": 0,
    "NO FAILURE FOUND": 1,
    "DEPENDS ON FILESYSTEM": 2,
    "UNSAFE": 3,
}


def _observes_from_trap(trap):
    observes = sorted({"data/state.json", *trap.paths})
    observes.extend({"list": d} for d in sorted(trap.listed_dirs))
    return observes


def _validate_check_args(timeout, fsync_fail, barriers, materialize, old, new):
    workload_timeout = None if timeout is None else validate_timeout(timeout)
    checks_timeout = None if workload_timeout is None else workload_timeout * 4.0
    resolved_ff = parse_fsync_fail(fsync_fail)
    if barriers and resolved_ff is not None:
        raise UsageError("--barriers cannot be combined with --fsync-fail")
    if materialize is not None:
        validate_materialize_dir(materialize)
    if old == new:
        raise UsageError(EQUAL_OLD_NEW_MSG)
    return workload_timeout, checks_timeout, resolved_ff


def validate_setup_name(name):
    """Validate a single --setup-file NAME (no separators, dot segments, or drive letters)."""
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or "\x00" in name
        or ntpath.splitdrive(name)[0]
    ):
        raise UsageError(
            f"invalid setup file name {name!r}; pass a single file name with no separators or drive letters"
        )
    return name


def normalize_setup_files(setup_files):
    """Validate a setup_files mapping and return (vfs_files_dict_or_None, sorted_names)."""
    if not setup_files:
        return None, ()
    if not isinstance(setup_files, dict):
        raise UsageError("setup_files must be a dict mapping file names to bytes")
    initial = {}
    total_bytes = 0
    for name, data in setup_files.items():
        validate_setup_name(name)
        if not isinstance(data, (bytes, bytearray)):
            raise UsageError(f"setup file {name!r} must have bytes content")
        raw = bytes(data)
        if len(raw) > MAX_FILE_SIZE:
            raise UsageError(f"setup file {name!r} exceeds maximum file size ({len(raw)} > {MAX_FILE_SIZE} bytes)")
        total_bytes += len(raw)
        if total_bytes > MAX_TOTAL_WRITTEN:
            raise UsageError(f"setup_files total size exceeds maximum ({total_bytes} > {MAX_TOTAL_WRITTEN} bytes)")
        initial[f"data/{name}"] = raw
    return initial, tuple(sorted(setup_files.keys()))


def _record_old_state_once(run_fn, save, load, old, files, workload_timeout, checks_timeout, seed):
    old_run = run_recorded(
        run_fn, dirs=["data"], files=files, funcs=(save, load), timeout=workload_timeout, seed=seed
    )
    _sanity_load(old_run.vfs, old_run.root, load, old, "save(old)", funcs=(save, load), timeout=checks_timeout)
    base_dirs, base_files = _snapshot_vfs(old_run.vfs)
    if "data" not in base_dirs:
        base_dirs.insert(0, "data")
    return base_dirs, base_files


def _record_old_state(
    save, load, old, resolved_order, order_source, workload_timeout, checks_timeout, seed,
    *, setup_files=None,
):
    initial_files, setup_names = normalize_setup_files(setup_files)

    def _run_old(root):
        _call_save(save, os.path.join(root, "data", "state.json"), old, resolved_order)

    def _run_old_twice(root):
        target = os.path.join(root, "data", "state.json")
        _call_save(save, target, old, resolved_order)
        _call_save(save, target, old, resolved_order)

    try:
        base_dirs, base_files = _record_old_state_once(
            _run_old, save, load, old, initial_files, workload_timeout, checks_timeout, seed
        )
        return base_dirs, base_files, False
    except WorkloadError as exc:
        if order_source == "default" and isinstance(exc.__cause__, TypeError):
            raise UsageError(f"{exc}; {_DISAGREE_TAIL}") from exc.__cause__
        if setup_names or not isinstance(exc.__cause__, FileNotFoundError):
            raise
        try:
            base_dirs, base_files = _record_old_state_once(
                _run_old_twice, save, load, old, {"data/state.json": b""},
                workload_timeout, checks_timeout, seed,
            )
            return base_dirs, base_files, True
        except (UnsupportedCallError, TimeLimitError):
            raise
        except Exception as retry_exc:
            raise WorkloadError(f"{exc}{_IN_PLACE_RETRY_SUFFIX}") from retry_exc


def _fault_observes(fault_run, clean_observes, save, load, new, checks_timeout):
    if fault_run.fsync_escaped:
        return clean_observes
    trap = _sanity_load(
        fault_run.vfs, fault_run.root, load, new, "save(new)",
        funcs=(save, load), timeout=checks_timeout,
    )
    return _observes_from_trap(trap)


def _run_single_fsync(clean_run, clean_observes, run_main, base_dirs, base_files, save, load, new, cfg):
    resolved_ff = cfg["resolved_ff"]
    total_fsyncs = len(clean_run.fsync_calls)
    if resolved_ff > total_fsyncs:
        raise UsageError(
            f"the run has only {total_fsyncs} file fsync calls; "
            f"--fsync-fail {resolved_ff} never fires"
        )
    main_run = run_recorded(
        run_main, dirs=base_dirs, files=base_files, funcs=(save, load),
        timeout=cfg["workload_timeout"], seed=cfg["seed"], fsync_fail=resolved_ff,
    )
    initial_observes = _fault_observes(main_run, clean_observes, save, load, new, cfg["checks_timeout"])
    fsync_info = {
        "mode": "single", "call": resolved_ff, "total": total_fsyncs, "escaped": main_run.fsync_escaped,
    }
    return main_run, initial_observes, fsync_info


def _run_one_fsync_fault(call_idx, clean_observes, run_main, base_dirs, base_files, properties, save, load, new, cfg):
    fault_run = run_recorded(
        run_main, dirs=base_dirs, files=base_files, funcs=(save, load),
        timeout=cfg["workload_timeout"], seed=cfg["seed"], fsync_fail=call_idx,
    )
    observes = _fault_observes(fault_run, clean_observes, save, load, new, cfg["checks_timeout"])
    return explore_properties(
        fault_run, properties, model=cfg["model"], torn=cfg["torn"], seed=cfg["seed"],
        max_states=cfg["max_states"], funcs=(save, load), timeout=cfg["checks_timeout"], observes=observes,
    )


def _update_worst_verdicts(prop_results, fault_res, call_idx):
    for prop in ("ATOMICITY", "DURABILITY"):
        _, cur_rec, _ = prop_results[prop]
        cand_rec = fault_res.verdicts[prop]
        if _VERDICT_SEVERITY[cand_rec.status] > _VERDICT_SEVERITY[cur_rec.status]:
            prop_results[prop] = (fault_res, cand_rec, call_idx)


def _run_each_fsync_report(clean_run, clean_observes, run_main, base_dirs, base_files, properties, save, load, cfg):
    total_calls = len(clean_run.fsync_calls)
    if total_calls == 0:
        raise UsageError("the run has only 0 file fsync calls; --fsync-fail each never fires")
    clean_res = explore_properties(
        clean_run, properties, model=cfg["model"], torn=cfg["torn"], seed=cfg["seed"],
        max_states=cfg["max_states"], funcs=(save, load), timeout=cfg["checks_timeout"], observes=clean_observes,
    )
    prop_results = {prop: (clean_res, clean_res.verdicts[prop], None) for prop in ("ATOMICITY", "DURABILITY")}
    rows = []
    for call_idx, (_ino, rel_path) in enumerate(clean_run.fsync_calls, start=1):
        fault_res = _run_one_fsync_fault(
            call_idx, clean_observes, run_main, base_dirs, base_files, properties, save, load, cfg["new"], cfg
        )
        rows.append((call_idx, rel_path, fault_res.verdicts["ATOMICITY"].text, fault_res.verdicts["DURABILITY"].text))
        _update_worst_verdicts(prop_results, fault_res, call_idx)
    combined_verdicts = {prop: prop_results[prop][1] for prop in ("ATOMICITY", "DURABILITY")}
    exit_code = exit_code_for_verdicts(combined_verdicts)
    combined_res = _replace(clean_res, verdicts=combined_verdicts, exit_code=exit_code)
    fsync_info = {"mode": "each", "total": total_calls, "rows": rows, "prop_results": prop_results}
    return _finalize_report(cfg, combined_res, fsync_info=fsync_info)


def _finalize_report(cfg, result, *, fsync_info=None, barrier_info=None):
    report = build_saver_report(
        cfg["save_name"], cfg["params_text"], cfg["resolved_order"], cfg["order_source"],
        cfg["loader_name"], cfg["old"], result, fsync_info=fsync_info, barrier_info=barrier_info,
        materialize_requested=cfg["materialize"] is not None,
        setup_retry=cfg["setup_retry"],
        setup_files=cfg["setup_names"],
    )
    if cfg["materialize"] is not None and report.failing_worlds:
        materialize_report(cfg["materialize"], report)
    return report


def _explore_and_report(main_run, initial_observes, properties, save, load, cfg, fsync_info):
    result = explore_properties(
        main_run, properties, model=cfg["model"], torn=cfg["torn"], seed=cfg["seed"],
        max_states=cfg["max_states"], funcs=(save, load), timeout=cfg["checks_timeout"], observes=initial_observes,
    )
    barrier_info = None
    if cfg["barriers"]:
        barrier_info = barrier_report(
            main_run, properties, model=cfg["model"], torn=cfg["torn"], seed=cfg["seed"],
            max_states=cfg["max_states"], funcs=(save, load), timeout=cfg["checks_timeout"],
            observes=initial_observes, baseline_result=result,
        )
    return _finalize_report(cfg, result, fsync_info=fsync_info, barrier_info=barrier_info)


def _run_clean_save(save, load, new, base_dirs, base_files, cfg):
    def _run_main(root):
        _call_save(save, os.path.join(root, "data", "state.json"), new, cfg["resolved_order"])
        ack("new")

    clean_run = run_recorded(
        _run_main, dirs=base_dirs, files=base_files, funcs=(save, load),
        timeout=cfg["workload_timeout"], seed=cfg["seed"],
    )
    trap = _sanity_load(
        clean_run.vfs, clean_run.root, load, new, "save(new)",
        funcs=(save, load), timeout=cfg["checks_timeout"],
    )
    return _run_main, clean_run, _observes_from_trap(trap)


def check_saver(
    save, load, old, new, *, order=None, model="both", torn=False, seed=DEFAULT_SEED,
    max_states=DEFAULT_MAX_STATES, timeout=DEFAULT_WORKLOAD_TIMEOUT,
    fsync_fail=None, barriers=False, materialize=None, setup_files=None,
):
    """Check atomicity and durability of save/load across power cuts and return a Report."""
    workload_timeout, checks_timeout, resolved_ff = _validate_check_args(
        timeout, fsync_fail, barriers, materialize, old, new
    )
    _, setup_names = normalize_setup_files(setup_files)
    resolved_order, order_source, params_text = _detect_order(save, order)
    cfg = {
        "model": model, "torn": torn, "seed": seed, "max_states": max_states,
        "workload_timeout": workload_timeout, "checks_timeout": checks_timeout,
        "resolved_ff": resolved_ff, "barriers": barriers, "materialize": materialize,
        "save_name": getattr(save, "__name__", repr(save)), "loader_name": getattr(load, "__name__", repr(load)),
        "params_text": params_text, "resolved_order": resolved_order, "order_source": order_source,
        "old": old, "new": new, "setup_names": setup_names,
    }
    base_dirs, base_files, setup_retry = _record_old_state(
        save, load, old, resolved_order, order_source, workload_timeout, checks_timeout, seed,
        setup_files=setup_files,
    )
    cfg["setup_retry"] = setup_retry
    run_main, clean_run, clean_observes = _run_clean_save(save, load, new, base_dirs, base_files, cfg)
    properties = {
        "ATOMICITY": _make_atomicity_check(load, old, new),
        "DURABILITY": _make_durability_check(load, new),
    }
    if resolved_ff == "each":
        return _run_each_fsync_report(
            clean_run, clean_observes, run_main, base_dirs, base_files, properties, save, load, cfg
        )
    if isinstance(resolved_ff, int):
        main_run, initial_observes, fsync_info = _run_single_fsync(
            clean_run, clean_observes, run_main, base_dirs, base_files, save, load, new, cfg
        )
    else:
        main_run, initial_observes, fsync_info = clean_run, clean_observes, None
    return _explore_and_report(main_run, initial_observes, properties, save, load, cfg, fsync_info)
