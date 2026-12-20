"""Recording sessions, ack() marker, and run_recorded() (single-threaded)."""

from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
import sys

from blackoutpy import determinism, patch, sweep, tempdir, tripwire
from blackoutpy.errors import (
    BlackoutpyError,
    NondeterminismError,
    WorkloadError,
    begin_error_recording,
    end_error_recording,
    get_recorded_errors,
    raise_if_swallowed,
)
from blackoutpy.fds import FakeFds
from blackoutpy.limits import DEFAULT_WORKLOAD_TIMEOUT, time_limit, validate_timeout
from blackoutpy.vfs import Vfs


VIRTUAL_ROOT = patch.DEFAULT_ROOT
_NON_MUTATING_CALLS = frozenset(("fsync", "fdatasync", "fsyncdir", "ack"))
_CURRENT_VFS = None


@dataclass(frozen=True)
class RecordedRun:
    """Result of executing a workload cleanly through run_recorded()."""

    oplog: dict
    root: str
    vfs: Vfs
    calls: list[dict]
    accepted: dict[str, int] = field(default_factory=dict)


def ack(token):
    """Record an acknowledgement marker inside an active session; no-op outside."""
    if _CURRENT_VFS is None:
        return None
    _CURRENT_VFS.ack(token)
    return None


def _keep_patch_rmtree(saved, saved_temp):
    # tempdir.py (outside this step's allowed files) still replaces shutil.rmtree without the
    # refusal marker; keep patch.py's MODULE_REFUSALS stub active for the session.
    if "shutil.rmtree" in saved and "shutil.rmtree" in saved_temp:
        parent, attr, _ = saved["shutil.rmtree"]
        setattr(parent, attr, saved_temp["shutil.rmtree"])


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
    _keep_patch_rmtree(saved, saved_temp)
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


def _execute_once(
    workload, dirs, files, root, funcs=(), timeout=DEFAULT_WORKLOAD_TIMEOUT, seed=tempdir.DEFAULT_TEMPDIR_SEED
):
    vfs = Vfs(dirs=dirs, files=files)
    accepted = {}
    fds = FakeFds(vfs)
    all_funcs = (workload, *funcs)
    det = determinism.install(seed=seed)
    saved = patch.install(
        vfs, fds, root=root, accepted=accepted, urandom_fn=det.urandom, getpid_fn=det.getpid
    )
    saved_temp = tempdir.install(vfs, root=root, seed=seed)
    _keep_patch_rmtree(saved, saved_temp)
    registry = sweep.build_registry(saved, saved_temp)
    saved_sweep = sweep.install_stdlib(registry) + sweep.install(all_funcs, registry)
    prev_errors = begin_error_recording()
    prev_dwb = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    prev_trip = tripwire.set_active(True)
    global _CURRENT_VFS
    prev = _CURRENT_VFS
    _CURRENT_VFS = vfs
    try:
        try:
            with time_limit(timeout):
                workload(root)
        except BaseException as exc:
            raise_if_swallowed(get_recorded_errors(), exc)
            if isinstance(exc, BlackoutpyError):
                raise
            if isinstance(exc, Exception):
                raise WorkloadError(f"workload raised {type(exc).__name__}: {exc}") from exc
            raise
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
    return vfs, accepted


def run_recorded(
    workload,
    *,
    dirs=(),
    files=None,
    root=VIRTUAL_ROOT,
    funcs=(),
    timeout=DEFAULT_WORKLOAD_TIMEOUT,
    seed=tempdir.DEFAULT_TEMPDIR_SEED,
):
    """Run workload twice on fresh Vfs instances, checking sanity and determinism."""
    resolved_timeout = None if timeout is None else validate_timeout(timeout)
    if os.path.exists(root):
        raise BlackoutpyError(
            f"virtual root {root!r} already exists on the real disk; choose a nonexistent path"
        )
    vfs1, accepted1 = _execute_once(
        workload, dirs, files, root, funcs=funcs, timeout=resolved_timeout, seed=seed
    )
    log1 = vfs1.oplog()
    if not any(call["call"] not in _NON_MUTATING_CALLS for call in log1["calls"]):
        raise WorkloadError("the workload made no file change under the virtual root")

    vfs2, _ = _execute_once(
        workload, dirs, files, root, funcs=funcs, timeout=resolved_timeout, seed=seed
    )
    log2 = vfs2.oplog()
    if json.dumps(log1, sort_keys=True) != json.dumps(log2, sort_keys=True):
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
    )
