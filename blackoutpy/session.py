"""Recording sessions, ack() marker, and run_recorded() (single-threaded)."""

from contextlib import contextmanager
from dataclasses import dataclass, field
import importlib
import json
import os
import sys

from blackoutpy import classification, determinism, patch, sweep, tempdir, tripwire
from blackoutpy.errors import (
    BlackoutpyError,
    NondeterminismError,
    WorkloadError,
    begin_error_recording,
    end_error_recording,
    get_recorded_errors,
    raise_if_swallowed,
)
from blackoutpy.faults import FsyncFault, parse_fsync_fail
from blackoutpy.fds import FakeFds
from blackoutpy.limits import DEFAULT_WORKLOAD_TIMEOUT, time_limit, validate_timeout
from blackoutpy.vfs import Vfs


VIRTUAL_ROOT = patch.DEFAULT_ROOT
_NON_MUTATING_CALLS = frozenset(("fsync", "fdatasync", "fsyncdir", "ack"))
_CURRENT_VFS = None


def _preload_refused_modules():
    """Import top-level MODULE_REFUSALS modules before determinism shims activate."""
    seen = set()
    for dotted in classification.MODULE_REFUSALS:
        top = dotted.split(".", 1)[0]
        if top in seen:
            continue
        seen.add(top)
        try:
            importlib.import_module(top)
        except ImportError:
            pass


_preload_refused_modules()


@dataclass(frozen=True)
class RecordedRun:
    """Result of executing a workload cleanly through run_recorded()."""

    oplog: dict
    root: str
    vfs: Vfs
    calls: list[dict]
    accepted: dict[str, int] = field(default_factory=dict)
    fsync_escaped: bool = False
    fsync_calls: tuple[tuple[int, str], ...] = ()
    sites: tuple = ()


def ack(token):
    """Record an acknowledgement marker inside an active session; no-op outside."""
    if _CURRENT_VFS is None:
        return None
    _CURRENT_VFS.ack(token)
    return None


@contextmanager
def activate(vfs, root=VIRTUAL_ROOT, seed=tempdir.DEFAULT_TEMPDIR_SEED, funcs=(), read_trap=None):
    """Install interception, tempdir, alias sweep, bytecode guard, and tripwire."""
    global _CURRENT_VFS
    fds = FakeFds(vfs)
    accepted = {}
    det = determinism.install(seed=seed)
    saved = patch.install(
        vfs, fds, root=root, accepted=accepted, urandom_fn=det.urandom, getpid_fn=det.getpid
    )
    saved_temp = tempdir.install(vfs, root=root, seed=seed)
    registry = sweep.build_registry(saved, saved_temp)
    saved_sweep = sweep.install_stdlib(registry) + (sweep.install(funcs, registry) if funcs else [])
    prev_errors = begin_error_recording()
    prev_dwb = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    prev_trip = tripwire.set_active(True)
    vfs.set_read_trap(read_trap)
    prev = _CURRENT_VFS
    _CURRENT_VFS = vfs
    try:
        yield vfs
    finally:
        _CURRENT_VFS = prev
        vfs.set_read_trap(None)
        tripwire.set_active(prev_trip)
        sys.dont_write_bytecode = prev_dwb
        end_error_recording(prev_errors)
        sweep.restore(saved_sweep)
        tempdir.restore(saved_temp)
        patch.restore(saved)
        determinism.restore(det)


def _caused_by(exc, target):
    """Return True if target appears in exc or its __cause__/__context__ chain."""
    if target is None:
        return False
    seen = set()
    stack = [exc]
    while stack:
        cur = stack.pop()
        if cur is target:
            return True
        ident = id(cur)
        if ident in seen:
            continue
        seen.add(ident)
        if cur.__cause__ is not None:
            stack.append(cur.__cause__)
        if cur.__context__ is not None:
            stack.append(cur.__context__)
    return False


def _execute_once(
    workload,
    dirs,
    files,
    root,
    funcs=(),
    timeout=DEFAULT_WORKLOAD_TIMEOUT,
    seed=tempdir.DEFAULT_TEMPDIR_SEED,
    fsync_fail=None,
):
    vfs = Vfs(dirs=dirs, files=files)
    accepted = {}
    fault = FsyncFault(plan=fsync_fail)
    fds = FakeFds(vfs, fault=fault)
    all_funcs = (workload, *funcs)
    det = determinism.install(seed=seed)
    saved = patch.install(
        vfs, fds, root=root, accepted=accepted, urandom_fn=det.urandom, getpid_fn=det.getpid
    )
    saved_temp = tempdir.install(vfs, root=root, seed=seed)
    registry = sweep.build_registry(saved, saved_temp)
    saved_sweep = sweep.install_stdlib(registry) + sweep.install(all_funcs, registry)
    prev_errors = begin_error_recording()
    prev_dwb = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    prev_trip = tripwire.set_active(True)
    global _CURRENT_VFS
    prev = _CURRENT_VFS
    _CURRENT_VFS = vfs
    escaped = False
    try:
        try:
            with time_limit(timeout):
                workload(root)
        except BaseException as exc:
            raise_if_swallowed(get_recorded_errors(), exc)
            if _caused_by(exc, fault.injected_error):
                escaped = True
            elif isinstance(exc, BlackoutpyError):
                raise
            elif isinstance(exc, Exception):
                raise WorkloadError(f"workload raised {type(exc).__name__}: {exc}") from exc
            else:
                raise
        if not escaped:
            raise_if_swallowed(get_recorded_errors())
    finally:
        _CURRENT_VFS = prev
        tripwire.set_active(prev_trip)
        sys.dont_write_bytecode = prev_dwb
        end_error_recording(prev_errors)
        sweep.restore(saved_sweep)
        tempdir.restore(saved_temp)
        patch.restore(saved)
        determinism.restore(det)
    return vfs, accepted, escaped, tuple(fault.paths)


def run_recorded(
    workload,
    *,
    dirs=(),
    files=None,
    root=VIRTUAL_ROOT,
    funcs=(),
    timeout=DEFAULT_WORKLOAD_TIMEOUT,
    seed=tempdir.DEFAULT_TEMPDIR_SEED,
    fsync_fail=None,
):
    """Run workload twice on fresh Vfs instances, checking sanity and determinism."""
    resolved_timeout = None if timeout is None else validate_timeout(timeout)
    resolved_ff = parse_fsync_fail(fsync_fail)
    if resolved_ff == "each":
        raise ValueError("run_recorded() accepts fsync_fail=None or a positive int, not 'each'")
    if os.path.exists(root):
        raise BlackoutpyError(
            f"virtual root {root!r} already exists on the real disk; choose a nonexistent path"
        )
    vfs1, accepted1, escaped1, fcalls1 = _execute_once(
        workload,
        dirs,
        files,
        root,
        funcs=funcs,
        timeout=resolved_timeout,
        seed=seed,
        fsync_fail=resolved_ff,
    )
    log1 = vfs1.oplog()
    if not escaped1 and not any(call["call"] not in _NON_MUTATING_CALLS for call in log1["calls"]):
        raise WorkloadError("the workload made no file change under the virtual root")

    vfs2, _, escaped2, _ = _execute_once(
        workload,
        dirs,
        files,
        root,
        funcs=funcs,
        timeout=resolved_timeout,
        seed=seed,
        fsync_fail=resolved_ff,
    )
    log2 = vfs2.oplog()
    if escaped1 != escaped2 or json.dumps(log1, sort_keys=True) != json.dumps(log2, sort_keys=True):
        raise NondeterminismError(
            "workload produced different operation logs on two runs; "
            "remove hidden state or randomness (module-level counters or caches can persist "
            "between runs; time-dependent values from datetime are not seeded; pass the value "
            "in as an argument)"
        )
    return RecordedRun(
        oplog=log1,
        root=root,
        vfs=vfs1,
        calls=list(log1["calls"]),
        accepted=dict(accepted1),
        fsync_escaped=escaped1,
        fsync_calls=fcalls1,
        sites=vfs1.sites(),
    )
