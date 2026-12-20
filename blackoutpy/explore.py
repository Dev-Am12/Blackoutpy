"""Front-door property exploration with observation-set pruning and read trap."""

from dataclasses import dataclass, replace

from blackoutpy.enumerate import DEFAULT_MAX_STATES, DEFAULT_SEED, check_property
from blackoutpy.errors import (
    BlackoutpyError,
    UsageError,
    get_recorded_errors,
    raise_if_swallowed,
)
from blackoutpy.faults import parse_fsync_fail
from blackoutpy.limits import DEFAULT_CHECKS_TIMEOUT, DEFAULT_WORKLOAD_TIMEOUT, time_limit, validate_timeout
from blackoutpy.model import ABSENT, OpLog, load_oplog, split_path
from blackoutpy.observe import ReadTrap, classify_pruning, pruning_active
from blackoutpy.session import RecordedRun, activate, run_recorded
from blackoutpy.shrink import DEFAULT_SHRINK_CAP, shrink_world
from blackoutpy.verdicts import VerdictRecord, combine, single
from blackoutpy.worlds import observe
from blackoutpy.vfs import Vfs


MAX_EXPANSION_ROUNDS = 3


@dataclass(frozen=True)
class ExploreResult:
    """Result of evaluating one or more properties over a recorded operation log."""

    recorded: RecordedRun
    log: OpLog
    observes: tuple
    model: str
    torn: bool
    seed: int
    max_states: int
    verdicts: dict[str, VerdictRecord]
    violation_messages: dict[str, str]
    sampled_info: tuple[tuple[str, int, int, int], ...]
    exit_code: int
    expanded_observes: tuple[str, ...] = ()


def _ancestors(path):
    """Yield every ancestor directory path of path (including root '')."""
    cur = path
    while True:
        parent, _ = split_path(cur)
        yield parent
        if parent == "":
            return
        cur = parent


def build_full_observes(log):
    """Build an observation set covering every file and directory named in log."""
    files = set()
    dirs = {""}
    for dpath in log.setup_dirs:
        dirs.add(dpath)
        dirs.update(_ancestors(dpath))
    for path, _ in log.setup_files:
        files.add(path)
        dirs.update(_ancestors(path))
    for call in log.calls:
        kind = call["call"]
        if kind in ("create", "unlink"):
            files.add(call["path"])
            dirs.update(_ancestors(call["path"]))
        elif kind in ("mkdir", "rmdir", "fsyncdir"):
            dpath = call["path"]
            dirs.add(dpath)
            if dpath != "":
                dirs.update(_ancestors(dpath))
        elif kind == "rename":
            for key in ("src", "dst"):
                files.add(call[key])
                dirs.update(_ancestors(call[key]))
    ordered_files = sorted(files)
    ordered_dirs = [{"list": d} for d in sorted(dirs)]
    return ordered_files + ordered_dirs


def _rebuild_vfs_from_image(observes, image):
    """Rebuild a volatile Vfs from a full-tree observed image."""
    raw_dirs = []
    files = {}
    for item, value in zip(observes, image):
        if value is ABSENT:
            continue
        if isinstance(item, dict) and "list" in item:
            dpath = item["list"]
            if dpath != "":
                raw_dirs.append(dpath)
        else:
            files[item] = value
    dirs = sorted(raw_dirs, key=lambda d: (d.count("/"), d))
    return Vfs(dirs=dirs, files=files)


def _inode_paths_map(log):
    mapping = {}
    for inode_id, (path, _) in enumerate(log.setup_files, start=1):
        mapping.setdefault(inode_id, set()).add(path)
    for op in log.micro_ops:
        if op.kind == "L" and isinstance(op.target, int):
            full = op.name if op.dir_path == "" else f"{op.dir_path}/{op.name}"
            mapping.setdefault(op.target, set()).add(full)
    return mapping


def _normalize_observes(observes, full_observes):
    """Ensure normalized list contains requested files plus all directory listings from full."""
    files = {item for item in observes if isinstance(item, str)}
    dirs = {item["list"] for item in observes if isinstance(item, dict) and "list" in item}
    dirs.update(item["list"] for item in full_observes if isinstance(item, dict) and "list" in item)
    return sorted(files) + [{"list": d} for d in sorted(dirs)]


def _wrap_checker(
    prop_name,
    check_fn,
    observes,
    root,
    cache,
    messages,
    funcs=(),
    *,
    obs_files=None,
    inode_paths=None,
    tainted_all=None,
    trap_hits=None,
):
    """Wrap check(root, acked) with per-(image, prop, acked) caching and a ReadTrap."""
    target_funcs = (check_fn, *funcs)

    def _checker(image, acked):
        key = (image, prop_name, acked)
        if key in cache:
            return cache[key]
        vfs = _rebuild_vfs_from_image(observes, image)
        trap = ReadTrap()
        try:
            with activate(vfs, root=root, funcs=target_funcs, read_trap=trap):
                try:
                    outcome = check_fn(root, acked)
                except BaseException as exc:
                    raise_if_swallowed(get_recorded_errors(), exc)
                    raise
                raise_if_swallowed(get_recorded_errors())
        except BlackoutpyError:
            raise
        except Exception as exc:
            _record_trap_hits(trap, obs_files, inode_paths, tainted_all, trap_hits)
            messages[key] = f"{type(exc).__name__}: {exc}"
            cache[key] = False
            return False

        _record_trap_hits(trap, obs_files, inode_paths, tainted_all, trap_hits)
        if outcome is None or outcome is True:
            cache[key] = True
            return True
        if outcome is False:
            messages[key] = "check returned False"
            cache[key] = False
            return False
        if isinstance(outcome, str) and outcome:
            messages[key] = outcome
            cache[key] = False
            return False
        messages[key] = f"check returned {outcome!r}"
        cache[key] = False
        return False

    return _checker


def _record_trap_hits(trap, obs_files, inode_paths, tainted_all, trap_hits):
    if trap_hits is None or obs_files is None:
        return
    for path in trap.paths:
        if path not in obs_files:
            trap_hits.add(path)
    if tainted_all and inode_paths:
        for ino in trap.read_inodes & tainted_all:
            for path in inode_paths.get(ino, ()):
                if path not in obs_files:
                    trap_hits.add(path)


def _shrink_verdict_record(log, observes, torn, record, wrapped, max_shrink_checks):
    """Shrink the failing world stored on a VerdictRecord and recompute its failing image."""
    fv = record.failing_verdict
    if fv is None or fv.failing_world is None:
        return record
    k = fv.crash_point
    acked = fv.acked

    def _still_fails(candidate_world):
        return not wrapped(observe(log, candidate_world, observes), acked)

    res = shrink_world(
        log, k, fv.failing_world, record.failing_model, torn, _still_fails,
        max_checks=max_shrink_checks,
    )
    shrunk_image = observe(log, res.world, observes)
    # Ensure the violation message cache is populated for the shrunk world's image.
    wrapped(shrunk_image, acked)
    new_fv = replace(fv, failing_world=res.world, failing_image=shrunk_image)
    return replace(
        record,
        failing_verdict=new_fv,
        shrink_hit_cap=res.hit_cap,
        shrink_cap=max_shrink_checks if res.hit_cap else None,
    )


def _run_properties_pass(
    log,
    recorded,
    properties,
    current_observes,
    full_observes,
    *,
    model,
    torn,
    seed,
    max_states,
    funcs,
    checks_timeout,
    max_shrink_checks,
    prune,
    has_recovery,
    pruner,
    inode_paths,
):
    obs_files = {item for item in current_observes if isinstance(item, str)}
    pruner_fn = classify_pruning if pruner is None else pruner
    tainted_all = set()
    if prune:
        for k in range(len(log.calls) + 1):
            _, _, tainted_k = pruner_fn(log, k, current_observes, has_recovery=has_recovery)
            tainted_all.update(tainted_k)
    trap_hits = set() if prune else None
    read_obs = full_observes if prune else None
    rebuild_obs = full_observes if prune else current_observes
    cache = {}
    messages = {}
    verdicts = {}
    violation_messages = {}
    sampled_info = []

    for prop_name, check_fn in properties.items():
        wrapped = _wrap_checker(
            prop_name,
            check_fn,
            rebuild_obs,
            recorded.root,
            cache,
            messages,
            funcs=funcs,
            obs_files=obs_files if prune else None,
            inode_paths=inode_paths,
            tainted_all=frozenset(tainted_all) if prune else None,
            trap_hits=trap_hits,
        )
        with time_limit(checks_timeout):
            if model == "both":
                sv = check_property(
                    log, "strict", current_observes, wrapped, torn=torn,
                    has_recovery=has_recovery, prune=prune, max_states=max_states,
                    seed=seed, pruner=pruner, read_observes=read_obs,
                )
                rv = check_property(
                    log, "relaxed", current_observes, wrapped, torn=torn,
                    has_recovery=has_recovery, prune=prune, max_states=max_states,
                    seed=seed, pruner=pruner, read_observes=read_obs,
                )
                rec = combine(sv, rv)
            else:
                mv = check_property(
                    log, model, current_observes, wrapped, torn=torn,
                    has_recovery=has_recovery, prune=prune, max_states=max_states,
                    seed=seed, pruner=pruner, read_observes=read_obs,
                )
                rec = single(mv)
            rec = _shrink_verdict_record(log, rebuild_obs, torn, rec, wrapped, max_shrink_checks)
        verdicts[prop_name] = rec
        sampled_info.extend(rec.sampled_crash_points)
        if rec.failing_verdict is not None:
            fv = rec.failing_verdict
            violation_messages[prop_name] = messages.get(
                (fv.failing_image, prop_name, fv.acked), ""
            )
    return verdicts, violation_messages, sampled_info, trap_hits or set()


def explore_properties(
    recorded,
    properties,
    *,
    model="both",
    torn=False,
    seed=DEFAULT_SEED,
    max_states=DEFAULT_MAX_STATES,
    funcs=(),
    timeout=DEFAULT_CHECKS_TIMEOUT,
    max_shrink_checks=DEFAULT_SHRINK_CAP,
    observes=None,
    has_recovery=False,
    pruner=None,
):
    """Evaluate named check(root, acked) properties with optional observation-contract pruning."""
    if model not in ("both", "strict", "relaxed"):
        raise UsageError(f"invalid model {model!r}; expected 'both', 'strict', or 'relaxed'")
    checks_timeout = None if timeout is None else validate_timeout(timeout)
    log = load_oplog(recorded.oplog)
    full_observes = build_full_observes(log)
    prune = pruning_active(observes, has_recovery=has_recovery)
    current_observes = _normalize_observes(observes, full_observes) if prune else full_observes
    inode_paths = _inode_paths_map(log)
    expanded = set()

    for round_idx in range(MAX_EXPANSION_ROUNDS + 1):
        verdicts, violation_messages, sampled_info, hits = _run_properties_pass(
            log,
            recorded,
            properties,
            current_observes,
            full_observes,
            model=model,
            torn=torn,
            seed=seed,
            max_states=max_states,
            funcs=funcs,
            checks_timeout=checks_timeout,
            max_shrink_checks=max_shrink_checks,
            prune=prune,
            has_recovery=has_recovery,
            pruner=pruner,
            inode_paths=inode_paths,
        )
        if not hits:
            break
        first_path = sorted(hits)[0]
        if round_idx >= MAX_EXPANSION_ROUNDS:
            raise UsageError(
                f"the check reads files Blackoutpy cannot predict ({first_path}); "
                "pass observes=[...] to explore or reduce what load reads"
            )
        expanded.update(hits)
        obs_files = {item for item in current_observes if isinstance(item, str)} | hits
        obs_dirs = [item for item in current_observes if isinstance(item, dict)]
        current_observes = sorted(obs_files) + obs_dirs

    exit_code = 1 if any(r.failing_verdict is not None for r in verdicts.values()) else 0
    return ExploreResult(
        recorded=recorded,
        log=log,
        observes=tuple(current_observes),
        model=model,
        torn=bool(torn),
        seed=seed,
        max_states=max_states,
        verdicts=verdicts,
        violation_messages=violation_messages,
        sampled_info=tuple(sampled_info),
        exit_code=exit_code,
        expanded_observes=tuple(sorted(expanded)),
    )


def explore(
    workload,
    check,
    *,
    setup=None,
    model="both",
    torn=False,
    seed=DEFAULT_SEED,
    max_states=DEFAULT_MAX_STATES,
    timeout=DEFAULT_WORKLOAD_TIMEOUT,
    observes=None,
    has_recovery=False,
    pruner=None,
    fsync_fail=None,
):
    """Record workload against setup and check one callable ('CHECK') or a dict of named checks."""
    workload_timeout = None if timeout is None else validate_timeout(timeout)
    checks_timeout = None if workload_timeout is None else workload_timeout * 4.0
    resolved_ff = parse_fsync_fail(fsync_fail)
    if resolved_ff == "each":
        raise UsageError("explore() accepts fsync_fail=None or a positive int, not 'each'")
    dirs = ()
    files = None
    if setup is not None:
        dirs = setup.get("dirs", ())
        files = setup.get("files")
    if isinstance(check, dict):
        properties = dict(check)
        check_funcs = tuple(properties.values())
    else:
        properties = {"CHECK": check}
        check_funcs = (check,)
    recorded = run_recorded(
        workload,
        dirs=dirs,
        files=files,
        funcs=(workload, *check_funcs),
        timeout=workload_timeout,
        seed=seed,
        fsync_fail=resolved_ff,
    )
    if isinstance(resolved_ff, int) and resolved_ff > len(recorded.fsync_calls):
        raise UsageError(
            f"the run has only {len(recorded.fsync_calls)} file fsync calls; "
            f"--fsync-fail {resolved_ff} never fires"
        )
    return explore_properties(
        recorded,
        properties,
        model=model,
        torn=torn,
        seed=seed,
        max_states=max_states,
        funcs=(workload, *check_funcs),
        timeout=checks_timeout,
        observes=observes,
        has_recovery=has_recovery,
        pruner=pruner,
    )
