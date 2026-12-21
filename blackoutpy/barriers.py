"""Barrier-necessity analysis by removing recorded fsync/fdatasync/fsyncdir calls."""

import copy
from itertools import combinations

from blackoutpy.enumerate import DEFAULT_MAX_STATES, DEFAULT_SEED
from blackoutpy.explore import explore_properties
from blackoutpy.limits import DEFAULT_CHECKS_TIMEOUT
from blackoutpy.report import sanitize_text
from blackoutpy.session import RecordedRun


MAX_BARRIERS = 40
MAX_PAIRS = 10
_BARRIER_CALLS = frozenset(("fsync", "fdatasync", "fsyncdir"))
_UNKNOWN_SITE = ("<unknown>", 0, "<unknown>")
_RANK = {
    "SAFE": 0,
    "NO FAILURE FOUND": 1,
    "DEPENDS ON FILESYSTEM": 2,
    "UNSAFE": 3,
}


def _drop_calls(oplog, drop_indices):
    """Return a copy of oplog without calls at indices in drop_indices."""
    return {
        "setup": copy.deepcopy(oplog["setup"]),
        "calls": [call for idx, call in enumerate(oplog["calls"]) if idx not in drop_indices],
    }


def _format_site(kind, site):
    fname, lineno, func = _UNKNOWN_SITE if site is None else site
    return f"{kind} {sanitize_text(fname)}:{lineno} {sanitize_text(func)}"


def _raises_rank(cand_verdicts, base_verdicts):
    return any(
        _RANK[cand_verdicts[prop].status] > _RANK[base_verdicts[prop].status]
        for prop in base_verdicts
    )


def _explore_without(recorded, drop_indices, properties, kwargs):
    mod_log = _drop_calls(recorded.oplog, drop_indices)
    mod_run = RecordedRun(
        oplog=mod_log,
        root=recorded.root,
        vfs=recorded.vfs,
        calls=list(mod_log["calls"]),
        accepted=recorded.accepted,
    )
    return explore_properties(mod_run, properties, **kwargs)


def _group_entries(recorded, tested_indices, load_bearing_set):
    groups = {}
    order = []
    calls = recorded.oplog["calls"]
    sites = recorded.sites
    for idx in tested_indices:
        kind = calls[idx]["call"]
        site = sites[idx] if idx < len(sites) and sites[idx] is not None else _UNKNOWN_SITE
        key = (kind, site)
        if key not in groups:
            groups[key] = {"kind": kind, "site": site, "calls": 0, "load_bearing": 0}
            order.append(key)
        groups[key]["calls"] += 1
        if idx in load_bearing_set:
            groups[key]["load_bearing"] += 1

    entries = []
    for key in order:
        item = groups[key]
        state = "LOAD-BEARING" if item["load_bearing"] > 0 else "REDUNDANT ALONE"
        entries.append({
            "state": state,
            "kind": item["kind"],
            "site": item["site"],
            "calls": item["calls"],
            "load_bearing": item["load_bearing"],
        })
    return entries


def _render_lines(entries, pairs, total_barriers, truncated, total_pairs=0, pairs_truncated=False):
    lines = ["barriers:   each fsync, fdatasync and directory fsync call is removed in turn"]
    if truncated:
        lines.append(f"barriers:   tested first {MAX_BARRIERS} of {total_barriers} barriers")
    if pairs_truncated:
        lines.append(f"barriers:   tested first {MAX_PAIRS} of {total_pairs} redundant barrier pairs")
    if not entries:
        lines.append("  no fsync, fdatasync or directory fsync call was recorded")
        return lines
    for entry in entries:
        state_col = f"{entry['state']:<16}"
        site_text = _format_site(entry["kind"], entry["site"])
        lines.append(
            f"  {state_col}  {site_text}  "
            f"({entry['load_bearing']} of {entry['calls']} calls load-bearing)"
        )
    seen_pairs = set()
    for kind1, site1, kind2, site2 in pairs:
        text = f"  NEEDED TOGETHER  {_format_site(kind1, site1)} + {_format_site(kind2, site2)}"
        if text not in seen_pairs:
            seen_pairs.add(text)
            lines.append(text)
    return lines


def _is_both_unsafe(base_verdicts):
    return (
        "ATOMICITY" in base_verdicts
        and "DURABILITY" in base_verdicts
        and base_verdicts["ATOMICITY"].status == "UNSAFE"
        and base_verdicts["DURABILITY"].status == "UNSAFE"
    )


def _select_barrier_indices(calls):
    all_indices = [
        idx for idx, call in enumerate(calls)
        if call["call"] in _BARRIER_CALLS and not call.get("fail", False)
    ]
    return all_indices, all_indices[:MAX_BARRIERS], len(all_indices) > MAX_BARRIERS


def _rank_single_barriers(recorded, tested_indices, properties, kwargs, base_verdicts):
    load_bearing = set()
    redundant = []
    for idx in tested_indices:
        cand = _explore_without(recorded, {idx}, properties, kwargs)
        if _raises_rank(cand.verdicts, base_verdicts):
            load_bearing.add(idx)
        else:
            redundant.append(idx)
    return load_bearing, redundant


def _find_needed_pairs(recorded, redundant, properties, kwargs, base_verdicts):
    pairs = []
    calls = recorded.oplog["calls"]
    sites = recorded.sites
    all_pairs = list(combinations(redundant, 2))
    total_pairs = len(all_pairs)
    pairs_truncated = total_pairs > MAX_PAIRS
    for idx_a, idx_b in all_pairs[:MAX_PAIRS]:
        cand = _explore_without(recorded, {idx_a, idx_b}, properties, kwargs)
        if _raises_rank(cand.verdicts, base_verdicts):
            site_a = sites[idx_a] if idx_a < len(sites) and sites[idx_a] is not None else _UNKNOWN_SITE
            site_b = sites[idx_b] if idx_b < len(sites) and sites[idx_b] is not None else _UNKNOWN_SITE
            pairs.append((calls[idx_a]["call"], site_a, calls[idx_b]["call"], site_b))
    return pairs, total_pairs, pairs_truncated


def barrier_report(
    recorded,
    properties,
    model="both",
    torn=False,
    seed=DEFAULT_SEED,
    *,
    max_states=DEFAULT_MAX_STATES,
    funcs=(),
    timeout=DEFAULT_CHECKS_TIMEOUT,
    observes=None,
    has_recovery=False,
    baseline_result=None,
):
    """Rank recorded non-failed barriers by removing each (and redundant pairs) in turn."""
    kwargs = {
        "model": model, "torn": torn, "seed": seed, "max_states": max_states,
        "funcs": funcs, "timeout": timeout, "observes": observes, "has_recovery": has_recovery,
    }
    base_res = explore_properties(recorded, properties, **kwargs) if baseline_result is None else baseline_result
    base_verdicts = base_res.verdicts
    if _is_both_unsafe(base_verdicts):
        return {
            "entries": [], "pairs": [], "truncated": False, "total_barriers": 0, "tested_barriers": 0,
            "total_pairs": 0, "pairs_truncated": False,
            "lines": ["barriers:   not ranked because ATOMICITY and DURABILITY are already UNSAFE"],
        }
    all_indices, tested_indices, truncated = _select_barrier_indices(recorded.oplog["calls"])
    load_bearing, redundant = _rank_single_barriers(recorded, tested_indices, properties, kwargs, base_verdicts)
    pairs, total_pairs, pairs_truncated = _find_needed_pairs(
        recorded, redundant, properties, kwargs, base_verdicts
    )
    entries = _group_entries(recorded, tested_indices, load_bearing)
    lines = _render_lines(entries, pairs, len(all_indices), truncated, total_pairs, pairs_truncated)
    return {
        "entries": entries, "pairs": pairs, "truncated": truncated,
        "total_barriers": len(all_indices), "tested_barriers": len(tested_indices),
        "total_pairs": total_pairs, "pairs_truncated": pairs_truncated, "lines": lines,
    }
