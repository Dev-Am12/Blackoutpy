"""High-level check_saver() runner with argument-order detection and sanity checks."""

import inspect
import os

from blackoutpy.enumerate import DEFAULT_MAX_STATES, DEFAULT_SEED
from blackoutpy.errors import (
    EQUAL_OLD_NEW_MSG,
    BlackoutpyError,
    UsageError,
    WorkloadError,
    get_recorded_errors,
    raise_if_swallowed,
)
from blackoutpy.barriers import barrier_report
from blackoutpy.explore import explore_properties
from blackoutpy.faults import parse_fsync_fail
from blackoutpy.limits import DEFAULT_CHECKS_TIMEOUT, DEFAULT_WORKLOAD_TIMEOUT, time_limit, validate_timeout
from blackoutpy.materialize import materialize_report, validate_materialize_dir
from blackoutpy.observe import ReadTrap
from blackoutpy.report import build_saver_report, shorten
from blackoutpy.session import ack, activate, run_recorded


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


def _run_each_fsync_report(
    clean_run,
    clean_observes,
    run_main,
    base_dirs,
    base_files,
    properties,
    save,
    load,
    *,
    model,
    torn,
    seed,
    max_states,
    workload_timeout,
    checks_timeout,
    save_name,
    params_text,
    resolved_order,
    order_source,
    loader_name,
    old,
    new,
):
    from dataclasses import replace as _replace

    total_calls = len(clean_run.fsync_calls)
    if total_calls == 0:
        raise UsageError("the run has only 0 file fsync calls; --fsync-fail each never fires")
    clean_res = explore_properties(
        clean_run,
        properties,
        model=model,
        torn=torn,
        seed=seed,
        max_states=max_states,
        funcs=(save, load),
        timeout=checks_timeout,
        observes=clean_observes,
    )
    prop_results = {
        prop: (clean_res, clean_res.verdicts[prop], None)
        for prop in ("ATOMICITY", "DURABILITY")
    }
    rows = []
    for call_idx, (_ino, rel_path) in enumerate(clean_run.fsync_calls, start=1):
        fault_run = run_recorded(
            run_main,
            dirs=base_dirs,
            files=base_files,
            funcs=(save, load),
            timeout=workload_timeout,
            seed=seed,
            fsync_fail=call_idx,
        )
        if fault_run.fsync_escaped:
            observes = clean_observes
        else:
            trap = _sanity_load(
                fault_run.vfs, fault_run.root, load, new, "save(new)",
                funcs=(save, load), timeout=checks_timeout,
            )
            observes = sorted({"data/state.json", *trap.paths})
            observes.extend({"list": d} for d in sorted(trap.listed_dirs))
        fault_res = explore_properties(
            fault_run,
            properties,
            model=model,
            torn=torn,
            seed=seed,
            max_states=max_states,
            funcs=(save, load),
            timeout=checks_timeout,
            observes=observes,
        )
        rows.append((
            call_idx,
            rel_path,
            fault_res.verdicts["ATOMICITY"].text,
            fault_res.verdicts["DURABILITY"].text,
        ))
        for prop in ("ATOMICITY", "DURABILITY"):
            _, cur_rec, _ = prop_results[prop]
            cand_rec = fault_res.verdicts[prop]
            if _VERDICT_SEVERITY[cand_rec.status] > _VERDICT_SEVERITY[cur_rec.status]:
                prop_results[prop] = (fault_res, cand_rec, call_idx)

    combined_verdicts = {prop: prop_results[prop][1] for prop in ("ATOMICITY", "DURABILITY")}
    exit_code = 1 if any(r.failing_verdict is not None for r in combined_verdicts.values()) else 0
    combined_res = _replace(clean_res, verdicts=combined_verdicts, exit_code=exit_code)
    fsync_info = {
        "mode": "each",
        "total": total_calls,
        "rows": rows,
        "prop_results": prop_results,
    }
    return build_saver_report(
        save_name,
        params_text,
        resolved_order,
        order_source,
        loader_name,
        old,
        combined_res,
        fsync_info=fsync_info,
    )


def check_saver(
    save,
    load,
    old,
    new,
    *,
    order=None,
    model="both",
    torn=False,
    seed=DEFAULT_SEED,
    max_states=DEFAULT_MAX_STATES,
    timeout=DEFAULT_WORKLOAD_TIMEOUT,
    fsync_fail=None,
    barriers=False,
    materialize=None,
):
    """Check atomicity and durability of save/load across power cuts and return a Report."""
    workload_timeout = None if timeout is None else validate_timeout(timeout)
    checks_timeout = None if workload_timeout is None else workload_timeout * 4.0
    resolved_ff = parse_fsync_fail(fsync_fail)
    if barriers and resolved_ff is not None:
        raise UsageError("--barriers cannot be combined with --fsync-fail")
    if materialize is not None:
        validate_materialize_dir(materialize)
    if old == new:
        raise UsageError(EQUAL_OLD_NEW_MSG)
    resolved_order, order_source, params_text = _detect_order(save, order)

    def _run_old(root):
        _call_save(save, os.path.join(root, "data", "state.json"), old, resolved_order)

    try:
        old_run = run_recorded(
            _run_old, dirs=["data"], funcs=(save, load), timeout=workload_timeout, seed=seed
        )
    except WorkloadError as exc:
        if order_source == "default" and isinstance(exc.__cause__, TypeError):
            raise UsageError(f"{exc}; {_DISAGREE_TAIL}") from exc.__cause__
        raise
    _sanity_load(
        old_run.vfs, old_run.root, load, old, "save(old)",
        funcs=(save, load), timeout=checks_timeout,
    )
    base_dirs, base_files = _snapshot_vfs(old_run.vfs)
    if "data" not in base_dirs:
        base_dirs.insert(0, "data")

    def _run_main(root):
        _call_save(save, os.path.join(root, "data", "state.json"), new, resolved_order)
        ack("new")

    clean_run = run_recorded(
        _run_main,
        dirs=base_dirs,
        files=base_files,
        funcs=(save, load),
        timeout=workload_timeout,
        seed=seed,
    )
    load_trap = _sanity_load(
        clean_run.vfs, clean_run.root, load, new, "save(new)",
        funcs=(save, load), timeout=checks_timeout,
    )
    clean_observes = sorted({"data/state.json", *load_trap.paths})
    clean_observes.extend({"list": d} for d in sorted(load_trap.listed_dirs))

    properties = {
        "ATOMICITY": _make_atomicity_check(load, old, new),
        "DURABILITY": _make_durability_check(load, new),
    }
    save_name = getattr(save, "__name__", repr(save))
    loader_name = getattr(load, "__name__", repr(load))
    if resolved_ff == "each":
        return _run_each_fsync_report(
            clean_run, clean_observes, _run_main, base_dirs, base_files, properties, save, load,
            model=model, torn=torn, seed=seed, max_states=max_states,
            workload_timeout=workload_timeout, checks_timeout=checks_timeout,
            save_name=save_name, params_text=params_text, resolved_order=resolved_order,
            order_source=order_source, loader_name=loader_name, old=old, new=new,
        )

    fsync_info = None
    if isinstance(resolved_ff, int):
        total_fsyncs = len(clean_run.fsync_calls)
        if resolved_ff > total_fsyncs:
            raise UsageError(
                f"the run has only {total_fsyncs} file fsync calls; "
                f"--fsync-fail {resolved_ff} never fires"
            )
        main_run = run_recorded(
            _run_main,
            dirs=base_dirs,
            files=base_files,
            funcs=(save, load),
            timeout=workload_timeout,
            seed=seed,
            fsync_fail=resolved_ff,
        )
        if main_run.fsync_escaped:
            initial_observes = clean_observes
        else:
            fault_trap = _sanity_load(
                main_run.vfs, main_run.root, load, new, "save(new)",
                funcs=(save, load), timeout=checks_timeout,
            )
            initial_observes = sorted({"data/state.json", *fault_trap.paths})
            initial_observes.extend({"list": d} for d in sorted(fault_trap.listed_dirs))
        fsync_info = {
            "mode": "single",
            "call": resolved_ff,
            "total": total_fsyncs,
            "escaped": main_run.fsync_escaped,
        }
    else:
        main_run = clean_run
        initial_observes = clean_observes

    result = explore_properties(
        main_run,
        properties,
        model=model,
        torn=torn,
        seed=seed,
        max_states=max_states,
        funcs=(save, load),
        timeout=checks_timeout,
        observes=initial_observes,
    )
    barrier_info = None
    if barriers:
        barrier_info = barrier_report(
            main_run,
            properties,
            model=model,
            torn=torn,
            seed=seed,
            max_states=max_states,
            funcs=(save, load),
            timeout=checks_timeout,
            observes=initial_observes,
            baseline_result=result,
        )
    report = build_saver_report(
        save_name,
        params_text,
        resolved_order,
        order_source,
        loader_name,
        old,
        result,
        fsync_info=fsync_info,
        barrier_info=barrier_info,
        materialize_requested=materialize is not None,
    )
    if materialize is not None and report.failing_worlds:
        materialize_report(materialize, report)
    return report
