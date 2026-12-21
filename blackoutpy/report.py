"""ASCII deterministic power-cut reports and bp1 replay tokens."""

import base64
from dataclasses import dataclass
import hashlib
import json
import os
import platform

from blackoutpy.model import SECTOR_SIZE, load_oplog
from blackoutpy.worlds import MAX_REPLAY_CANDIDATES, replay_combo_count
from blackoutpy.rawio import VIRTUAL_BUFFER_SIZE


CAUSE_A = (
    "the rename reached the disk before the new file's contents did, so the new name "
    "points at a file with missing data. Fix: fsync the file before renaming it."
)
CAUSE_C = (
    "the file's size reached the disk without the bytes that belong to it "
    "(an in-place overwrite or an unsafe append). Fix: write a new temporary file, "
    "fsync it, rename it over the original, then fsync the directory."
)
CAUSE_B = (
    "the program reported success before everything that makes the data durable had "
    "completed, so the old state came back. Fix: fsync the file, rename it, fsync the "
    "directory, and only then report success."
)
CAUSE_D = (
    "some operations before the power cut had reached the disk and others had not, "
    "in an order your check does not accept."
)


@dataclass(frozen=True)
class Report:
    """Rendered report text, exit code, verdict records, and failing metadata."""

    text: str
    exit_code: int
    verdicts: dict
    oplog: dict
    failing_details: dict
    barriers: list | None = None
    failing_worlds: tuple = ()

    def __str__(self):
        return self.text


_CONTROL_ESCAPES = {
    "\n": r"\n",
    "\r": r"\r",
    "\t": r"\t",
}


def sanitize_text(text):
    """Escape every character outside printable ASCII (32..126); keep backslashes single."""
    out = []
    for ch in str(text):
        code = ord(ch)
        if 32 <= code <= 126:
            out.append(ch)
        elif ch in _CONTROL_ESCAPES:
            out.append(_CONTROL_ESCAPES[ch])
        elif code <= 0xFF:
            out.append(f"\\x{code:02x}")
        elif code <= 0xFFFF:
            out.append(f"\\u{code:04x}")
        else:
            out.append(f"\\U{code:08x}")
    return "".join(out)


def shorten(text, limit=140):
    """Shorten text to at most limit characters using '...' when truncated."""
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _inode_paths_per_call(log):
    """Map each call index to the inode->path snapshot valid when that call ran."""
    current = {}
    for inode_id, (path, _) in enumerate(log.setup_files, start=1):
        current[inode_id] = path
    path_to_inode = {path: inode_id for inode_id, path in current.items()}
    snapshots = []
    for call in log.calls:
        snapshots.append(dict(current))
        kind = call["call"]
        if kind == "create":
            current[call["inode"]] = call["path"]
            path_to_inode[call["path"]] = call["inode"]
        elif kind == "rename":
            src, dst = call["src"], call["dst"]
            ino = path_to_inode.pop(src, None)
            if ino is not None:
                path_to_inode[dst] = ino
                current[ino] = dst
        elif kind == "unlink":
            path_to_inode.pop(call["path"], None)
    return snapshots


def _format_step(call, inode_paths):
    kind = call["call"]
    if kind in ("create", "mkdir", "unlink", "rmdir"):
        return f"{kind} {sanitize_text(call['path'])}"
    if kind == "rename":
        return f"rename {sanitize_text(call['src'])} -> {sanitize_text(call['dst'])}"
    if kind == "write":
        nbytes = len(bytes.fromhex(call["data"]["hex"]))
        path = sanitize_text(inode_paths.get(call["inode"], f"inode {call['inode']}"))
        return f"write {nbytes} bytes at offset {call['offset']} of {path}"
    if kind == "truncate":
        path = sanitize_text(inode_paths.get(call["inode"], f"inode {call['inode']}"))
        return f"truncate {path} to {call['size']} bytes"
    if kind in ("fsync", "fdatasync"):
        path = sanitize_text(inode_paths.get(call["inode"], f"inode {call['inode']}"))
        return f"{kind} {path}"
    if kind == "fsyncdir":
        dpath = sanitize_text(call["path"]) if call["path"] else "."
        return f"fsync directory {dpath}"
    return f"acknowledge {sanitize_text(call['token'])}"


def _format_lost(log, k, world, snapshots):
    persisted = {op.op_id: torn_at for op, torn_at in world.choices}
    ops_by_call = {}
    for op in log.micro_ops:
        if op.call_index < k:
            ops_by_call.setdefault(op.call_index, []).append(op)

    parts = []
    for idx in range(k):
        ops = ops_by_call.get(idx)
        if not ops:
            continue
        step_text = _format_step(log.calls[idx], snapshots[idx])
        torn_op = next(
            (op for op in ops if op.kind == "W" and persisted.get(op.op_id) is not None),
            None,
        )
        if torn_op is not None:
            j = persisted[torn_op.op_id]
            kept = ((torn_op.offset // SECTOR_SIZE) + j) * SECTOR_SIZE - torn_op.offset
            parts.append(
                f"step {idx + 1} ({step_text} : only the first {kept} of "
                f"{len(torn_op.data)} bytes reached the disk)"
            )
        elif any(op.op_id not in persisted for op in ops):
            parts.append(f"step {idx + 1} ({step_text})")

    return ", ".join(parts) if parts else "nothing before the cut was lost"


def _select_cause(prop_name, log, k, world):
    for op, torn_at in world.choices:
        if op.kind == "W" and torn_at is not None:
            kept = ((op.offset // SECTOR_SIZE) + torn_at) * SECTOR_SIZE - op.offset
            total = len(op.data)
            return (
                f"a write was torn: only the first {kept} bytes of {total} reached the disk. "
                "Fix: protect each record with a checksum that covers its length and payload, "
                "and fsync before reporting success."
            )

    persisted = {op.op_id: (op, torn_at) for op, torn_at in world.choices}
    lost_before_k = [
        op
        for op in log.micro_ops
        if op.call_index < k
        and (op.op_id not in persisted or persisted[op.op_id][1] is not None)
    ]

    for op, _ in persisted.values():
        if op.kind == "L" and op.group_id is not None:
            if any(
                lo.kind in ("W", "S") and lo.inode == op.target and lo.op_id < op.op_id
                for lo in lost_before_k
            ):
                return CAUSE_A

    # Also treat a later un-emitted W on the same inode as missing when an S persisted
    # (for example S1's earliest failing cut right after truncate before write runs).
    unpersisted_writes = [
        op
        for op in log.micro_ops
        if op.kind == "W"
        and (op.op_id not in persisted or persisted[op.op_id][1] is not None)
    ]
    for op, _ in persisted.values():
        if op.kind == "S" and any(wo.inode == op.inode for wo in unpersisted_writes):
            return CAUSE_C

    if prop_name == "DURABILITY":
        return CAUSE_B
    return CAUSE_D


def oplog_fingerprint(oplog_dict):
    """Return the canonical 16-hex-char SHA-256 fingerprint of an operation log."""
    canonical_log = json.dumps(oplog_dict, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(canonical_log).hexdigest()[:16]


def make_replay_token(oplog_dict, k, model_name, torn, world, seed, *, fsync_fail=None, log=None):
    """Build a canonical bp1.<base64url> replay token for a failing world."""
    world_ids = sorted(op.op_id for op, _ in world.choices)
    payload = {
        "v": 1,
        "k": k,
        "model": model_name,
        "torn": bool(torn),
        "world": world_ids,
        "seed": seed,
        "log": oplog_fingerprint(oplog_dict),
    }
    if fsync_fail is not None:
        payload["ff"] = fsync_fail
    if torn:
        torn_pairs = sorted([op.op_id, ta] for op, ta in world.choices if ta is not None)
        if torn_pairs:
            payload["tears"] = torn_pairs
        else:
            resolved_log = load_oplog(oplog_dict) if log is None else log
            if replay_combo_count(resolved_log, k, world_ids, True) > MAX_REPLAY_CANDIDATES:
                payload["tears"] = []
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    return f"bp1.{encoded}"


def _collapse_runs(nums):
    """Collapse sorted integers into comma-separated text; runs of >= 3 become a-b."""
    if not nums:
        return ""
    parts = []
    start = end = nums[0]
    for num in nums[1:]:
        if num == end + 1:
            end = num
        else:
            parts.append(
                f"{start}-{end}" if end - start >= 2 else (f"{start}, {end}" if end > start else str(start))
            )
            start = end = num
    parts.append(
        f"{start}-{end}" if end - start >= 2 else (f"{start}, {end}" if end > start else str(start))
    )
    return ", ".join(parts)


def _format_search_line(result):
    total_cps = len(result.log.calls) + 1
    if not result.sampled_info:
        return f"exhaustive at all {total_cps} crash points"
    cps = sorted({k for _, k, _, _ in result.sampled_info})
    checked = sum(c for _, _, c, _ in result.sampled_info)
    total = sum(t for _, _, _, t in result.sampled_info)
    return f"sampled at crash points {_collapse_runs(cps)}: {checked} of {total} worlds"


def format_failure_block(
    prop_name,
    log,
    k,
    model_name,
    torn,
    world,
    oplog_dict,
    seed,
    violation_message,
    *,
    snapshots=None,
    shrink_hit_cap=False,
    shrink_cap=None,
    fsync_fail=None,
):
    """Render one canonical failure block and return (lines, detail_dict)."""
    snaps = _inode_paths_per_call(log) if snapshots is None else snapshots
    lines = [
        "",
        f"{prop_name} failure: smallest failing timeline (model: {model_name})",
    ]
    for idx in range(k):
        lines.append(f"   {idx + 1}. {_format_step(log.calls[idx], snaps[idx])}")
    lines.append("   ---------- POWER CUT HERE ----------")
    lines.append(f"   lost:      {_format_lost(log, k, world, snaps)}")
    recovered = shorten(sanitize_text(violation_message))
    lines.append(f"   recovered: {recovered}")
    cause = _select_cause(prop_name, log, k, world)
    lines.append(f"   cause:     {cause}")
    token = make_replay_token(
        oplog_dict, k, model_name, torn, world, seed, fsync_fail=fsync_fail, log=log
    )
    if shrink_hit_cap:
        lines.append(
            f"shrink: stopped at {shrink_cap} checks (smallest failing world confirmed so far)"
        )
    lines.append(f"replay token: {token}")
    return lines, {"crash_point": k, "model": model_name, "cause": cause, "token": token}


def _format_failure_block(prop_name, record, result, snapshots, *, fsync_fail=None):
    fv = record.failing_verdict
    return format_failure_block(
        prop_name,
        result.log,
        fv.crash_point,
        record.failing_model,
        result.torn,
        fv.failing_world,
        result.recorded.oplog,
        result.seed,
        result.violation_messages.get(prop_name, ""),
        snapshots=snapshots,
        shrink_hit_cap=record.shrink_hit_cap,
        shrink_cap=record.shrink_cap,
        fsync_fail=fsync_fail,
    )


def _largest_multi_sector_write(log):
    """Return (length, sector_count) for the largest single write spanning >= 2 sectors."""
    best = None
    for call in log.calls:
        if call["call"] != "write":
            continue
        nbytes = len(bytes.fromhex(call["data"]["hex"]))
        if nbytes == 0:
            continue
        offset = call["offset"]
        first_sector = offset // SECTOR_SIZE
        last_sector = (offset + nbytes - 1) // SECTOR_SIZE
        sectors = last_sector - first_sector + 1
        if sectors >= 2:
            if best is None or nbytes > best[0] or (nbytes == best[0] and sectors > best[1]):
                best = (nbytes, sectors)
    return best


def _report_header_lines(
    safe_save, safe_params, order, order_source, safe_loader, old_val, result, fsync_info,
    setup_retry, setup_files=(),
):
    models_text = "strict, relaxed" if result.model == "both" else result.model
    torn_text = "on" if result.torn else "off"
    old_repr = shorten(sanitize_text(ascii(old_val)))
    lines = [
        "Blackoutpy power-cut report",
        f"saver:      {safe_save}({safe_params})   argument order: {order} ({order_source})",
        f"loader:     {safe_loader}(path)",
        f"scenario:   the file holds {old_repr}; {safe_save}(new) runs; then the program reports success",
    ]
    if setup_files:
        names = ", ".join(sanitize_text(name) for name in sorted(setup_files))
        lines.append(f"setup:      files placed before save(old): {names}")
    elif setup_retry:
        lines.append(
            "setup:      save(old) needs an existing file; "
            "started from an empty data/state.json and ran save(old) twice"
        )
    lines.append(f"models:     {models_text}   torn writes: {torn_text}")
    if fsync_info is not None and fsync_info["mode"] == "single":
        tail = " and save() did not catch it" if fsync_info["escaped"] else ""
        lines.append(f"fsync-fail:  call {fsync_info['call']} of {fsync_info['total']} raised EIO{tail}")
    lines.append(
        f"settings:   buffer size {VIRTUAL_BUFFER_SIZE} bytes | seed {result.seed} | "
        f"python {platform.python_version()} | platform {os.name}"
    )
    if result.recorded.accepted:
        items = ", ".join(
            f"{sanitize_text(name)} x{count}" for name, count in sorted(result.recorded.accepted.items())
        )
        lines.append(f"accepted:   {items} (run, not modelled)")
    if not result.torn:
        multi = _largest_multi_sector_write(result.log)
        if multi is not None:
            nbytes, sectors = multi
            lines.append(
                f"note:       a write of {nbytes} bytes spans {sectors} sectors; "
                "rerun with --torn to test torn writes"
            )
    if result.expanded_observes:
        names = ", ".join(sanitize_text(n) for n in sorted(result.expanded_observes))
        lines.append(f"observation: expanded to include {names}")
    return lines


def _report_verdict_lines(result, fsync_info, barrier_info):
    lines = [f"search:     {_format_search_line(result)}"]
    if fsync_info is not None and fsync_info["mode"] == "each":
        lines.append(f"fsync-fail:  each of {fsync_info['total']} file fsync calls fails once, in turn")
        for call_idx, rel_path, atom_text, dur_text in fsync_info["rows"]:
            lines.append(f"  call {call_idx} ({sanitize_text(rel_path)}): ATOMICITY {atom_text}, DURABILITY {dur_text}")
    lines.extend([
        "",
        f"ATOMICITY   {result.verdicts['ATOMICITY'].text}",
        f"DURABILITY  {result.verdicts['DURABILITY'].text}",
    ])
    if barrier_info is not None:
        lines.extend(barrier_info["lines"])
    return lines


def _collect_failure_blocks(result, fsync_info):
    lines = []
    failing_details = {}
    failing_worlds = []
    if fsync_info is not None and fsync_info["mode"] == "each":
        for prop_name in ("ATOMICITY", "DURABILITY"):
            p_res, rec, ff_idx = fsync_info["prop_results"][prop_name]
            if rec.failing_verdict is not None:
                snaps = _inode_paths_per_call(p_res.log)
                block, detail = _format_failure_block(prop_name, rec, p_res, snaps, fsync_fail=ff_idx)
                lines.extend(block)
                failing_details[prop_name] = detail
                timeline_text = "\n".join(block[1:]) + "\n"
                failing_worlds.append((prop_name, p_res.log, rec.failing_verdict.failing_world, timeline_text))
        return lines, failing_details, failing_worlds, (1 if failing_details else 0)
    ff_idx = fsync_info["call"] if fsync_info is not None else None
    snapshots = _inode_paths_per_call(result.log)
    for prop_name in ("ATOMICITY", "DURABILITY"):
        rec = result.verdicts[prop_name]
        if rec.failing_verdict is not None:
            block, detail = _format_failure_block(prop_name, rec, result, snapshots, fsync_fail=ff_idx)
            lines.extend(block)
            failing_details[prop_name] = detail
            timeline_text = "\n".join(block[1:]) + "\n"
            failing_worlds.append((prop_name, result.log, rec.failing_verdict.failing_world, timeline_text))
    return lines, failing_details, failing_worlds, result.exit_code


def build_saver_report(
    save_name,
    params_text,
    order,
    order_source,
    loader_name,
    old_val,
    result,
    *,
    fsync_info=None,
    barrier_info=None,
    materialize_requested=False,
    setup_retry=False,
    setup_files=(),
):
    """Render a deterministic ASCII report for check_saver()."""
    lines = _report_header_lines(
        sanitize_text(save_name), sanitize_text(params_text), order, order_source,
        sanitize_text(loader_name), old_val, result, fsync_info, setup_retry, setup_files,
    )
    lines.extend(_report_verdict_lines(result, fsync_info, barrier_info))
    block_lines, failing_details, failing_worlds, exit_code = _collect_failure_blocks(result, fsync_info)
    lines.extend(block_lines)
    if materialize_requested and not failing_worlds:
        lines.append("materialize: nothing to write, no failing world")
    return Report(
        text="\n".join(lines) + "\n",
        exit_code=exit_code,
        verdicts=dict(result.verdicts),
        oplog=result.recorded.oplog,
        failing_details=failing_details,
        barriers=None if barrier_info is None else list(barrier_info["entries"]),
        failing_worlds=tuple(failing_worlds),
    )
