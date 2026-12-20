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
from blackoutpy.explore import explore_properties
from blackoutpy.limits import DEFAULT_CHECKS_TIMEOUT, DEFAULT_WORKLOAD_TIMEOUT, time_limit, validate_timeout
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
):
    """Check atomicity and durability of save/load across power cuts and return a Report."""
    workload_timeout = None if timeout is None else validate_timeout(timeout)
    checks_timeout = None if workload_timeout is None else workload_timeout * 4.0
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

    main_run = run_recorded(
        _run_main,
        dirs=base_dirs,
        files=base_files,
        funcs=(save, load),
        timeout=workload_timeout,
        seed=seed,
    )
    load_trap = _sanity_load(
        main_run.vfs, main_run.root, load, new, "save(new)",
        funcs=(save, load), timeout=checks_timeout,
    )
    initial_observes = sorted({"data/state.json", *load_trap.paths})
    initial_observes.extend({"list": d} for d in sorted(load_trap.listed_dirs))

    properties = {
        "ATOMICITY": _make_atomicity_check(load, old, new),
        "DURABILITY": _make_durability_check(load, new),
    }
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
    save_name = getattr(save, "__name__", repr(save))
    loader_name = getattr(load, "__name__", repr(load))
    return build_saver_report(
        save_name, params_text, resolved_order, order_source, loader_name, old, result
    )
