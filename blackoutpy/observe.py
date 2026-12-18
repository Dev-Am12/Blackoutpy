"""Observation-set reachability and pruning classification (docs/MODEL.md M7.8-M7.11)."""

from blackoutpy.model import dir_exists, split_path
from blackoutpy.worlds import classify_barriers


def pruning_active(observes, *, has_recovery=False):
    """Return True when observation-set pruning is permitted (M7.11)."""
    return observes is not None and not has_recovery


def reachable_inodes(log, k, observes):
    """Return the set R(k) of inodes reachable from observed file items (M7.8)."""
    if observes is None:
        return frozenset()
    obs_files = {item for item in observes if isinstance(item, str)}
    if not obs_files:
        return frozenset()

    base_entries = dict(log.base_entries)
    reachable = set()
    for path in obs_files:
        parent, name = split_path(path)
        if dir_exists(base_entries, parent):
            target = base_entries.get((parent, name))
            if isinstance(target, int):
                reachable.add(target)

    for op in log.micro_ops:
        if op.call_index >= k or op.kind != "L" or not isinstance(op.target, int):
            continue
        full_path = op.name if op.dir_path == "" else f"{op.dir_path}/{op.name}"
        if full_path in obs_files:
            reachable.add(op.target)

    return frozenset(reachable)


def classify_pruning(log, k, observes, *, has_recovery=False):
    """Return (reachable, prunable_op_ids, tainted_inodes) at crash point k (M7.8)."""
    if not pruning_active(observes, has_recovery=has_recovery):
        return frozenset(), frozenset(), frozenset()

    reachable = reachable_inodes(log, k, observes)
    _, lost = classify_barriers(log, k)
    prunable = set()
    tainted = set()
    for op in log.micro_ops:
        if op.call_index >= k or op.op_id in lost:
            continue
        if op.kind in ("W", "S") and op.inode not in reachable:
            prunable.add(op.op_id)
            tainted.add(op.inode)
    return reachable, frozenset(prunable), frozenset(tainted)


def tainted_inodes(log, k, observes, *, has_recovery=False):
    """Return the set of inodes with at least one pruned micro-op at k (M7.8)."""
    _, _, tainted = classify_pruning(log, k, observes, has_recovery=has_recovery)
    return tainted
