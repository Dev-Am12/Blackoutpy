"""Barrier classification, world enumeration, and observation (docs/MODEL.md 3.5-6)."""

from dataclasses import dataclass
from itertools import product
import math

from blackoutpy.model import (
    ABSENT,
    SECTOR_SIZE,
    MicroOp,
    OpLogError,
    dir_exists,
    is_nonneg_int,
    split_path,
    validate_path,
)


MAX_REPLAY_CANDIDATES = 65536


@dataclass(frozen=True)
class Unit:
    """One persistence unit at a crash point (docs/MODEL.md section 5)."""

    ops: tuple[MicroOp, ...]
    forced: bool
    tear_points: tuple[int, ...]


@dataclass(frozen=True)
class World:
    """One possible durable state at crash point k (docs/MODEL.md section 5)."""

    crash_point: int
    choices: tuple[tuple[MicroOp, int | None], ...]


def _check_crash_point(log, k):
    if not is_nonneg_int(k) or k > len(log.calls):
        raise ValueError(f"crash point k={k!r} out of range 0..{len(log.calls)}")


def acked_tokens(log, k):
    """Return the set of ack tokens from calls with index below k (section 2)."""
    _check_crash_point(log, k)
    return frozenset(call["token"] for call in log.calls[:k] if call["call"] == "ack")


def classify_barriers(log, k):
    """Return (forced_ids, lost_ids) at crash point k (sections 4 and 6, M4.5)."""
    _check_crash_point(log, k)
    forced = set()
    lost = set()
    group_members = {}
    for op in log.micro_ops:
        if op.call_index < k and op.group_id is not None:
            group_members.setdefault(op.group_id, []).append(op.op_id)

    for idx, call in enumerate(log.calls[:k]):
        cname = call["call"]
        if cname in ("fsync", "fdatasync"):
            inode = call["inode"]
            failed = call.get("fail", False)
            for op in log.micro_ops:
                if op.call_index >= idx or op.kind not in ("W", "S") or op.inode != inode:
                    continue
                if failed:
                    if op.op_id not in forced:
                        lost.add(op.op_id)
                elif op.op_id not in lost:
                    forced.add(op.op_id)
        elif cname == "fsyncdir":
            dpath = call["path"]
            for op in log.micro_ops:
                if op.call_index >= idx or op.kind not in ("L", "U") or op.dir_path != dpath:
                    continue
                if op.op_id in lost:
                    continue
                forced.add(op.op_id)
                if op.group_id is not None:
                    for member_id in group_members[op.group_id]:
                        if member_id not in lost:
                            forced.add(member_id)

    return frozenset(forced), frozenset(lost)


def tear_points(offset, length):
    """Return segment tear points for a write (docs/MODEL.md M5.4)."""
    if length <= 0:
        return ()
    first_sector = offset // SECTOR_SIZE
    last_sector = (offset + length - 1) // SECTOR_SIZE
    count = last_sector - first_sector + 1
    return tuple(sorted({j for j in (1, count // 2, count - 1) if 1 <= j <= count - 1}))


def build_units(log, k):
    """Group non-lost micro-ops before crash point k into ordered units (section 5)."""
    forced, lost = classify_barriers(log, k)
    pending = [op for op in log.micro_ops if op.call_index < k and op.op_id not in lost]
    units = []
    i = 0
    while i < len(pending):
        op = pending[i]
        if op.group_id is not None:
            group = [op]
            i += 1
            while i < len(pending) and pending[i].group_id == op.group_id:
                group.append(pending[i])
                i += 1
            is_forced = any(m.op_id in forced for m in group)
            units.append(Unit(ops=tuple(group), forced=is_forced, tear_points=()))
        else:
            is_forced = op.op_id in forced
            tps = tear_points(op.offset, len(op.data)) if (op.kind == "W" and not is_forced) else ()
            units.append(Unit(ops=(op,), forced=is_forced, tear_points=tps))
            i += 1
    return units


def world_count(log, k, model, torn=False):
    """Compute the world count at crash point k without materialising worlds (M7.2)."""
    if model not in ("strict", "relaxed"):
        raise ValueError(f"unknown model {model!r}; expected 'strict' or 'relaxed'")
    units = build_units(log, k)
    if model == "strict":
        last_forced = max((i for i, u in enumerate(units) if u.forced), default=-1)
        count = 0
        for t in range(last_forced + 1, len(units) + 1):
            count += 1
            if torn and t < len(units):
                count += len(units[t].tear_points)
        return count

    total = 1
    for unit in units:
        if unit.forced:
            continue
        total *= 2 + (len(unit.tear_points) if torn else 0)
    return total


def iter_worlds(log, k, model, torn=False):
    """Yield every allowed World at crash point k exhaustively (section 5)."""
    if model not in ("strict", "relaxed"):
        raise ValueError(f"unknown model {model!r}; expected 'strict' or 'relaxed'")
    units = build_units(log, k)
    if model == "strict":
        last_forced = max((i for i, u in enumerate(units) if u.forced), default=-1)
        for t in range(last_forced + 1, len(units) + 1):
            prefix = tuple((op, None) for u in units[:t] for op in u.ops)
            yield World(crash_point=k, choices=prefix)
            if torn and t < len(units):
                for j in units[t].tear_points:
                    yield World(crash_point=k, choices=prefix + ((units[t].ops[0], j),))
        return

    options = []
    for unit in units:
        if unit.forced:
            options.append((("full", None),))
        else:
            choices = [("skip", None), ("full", None)]
            if torn:
                choices.extend(("tear", j) for j in unit.tear_points)
            options.append(tuple(choices))

    for combo in product(*options):
        selected = []
        for unit, (state, torn_at) in zip(units, combo):
            if state == "full":
                selected.extend((op, None) for op in unit.ops)
            elif state == "tear":
                selected.append((unit.ops[0], torn_at))
        yield World(crash_point=k, choices=tuple(selected))


def unit_replay_choices(unit, target_ids, torn):
    """Return replay choice tuples for one Unit matching target_ids, or None if impossible."""
    op_ids = {op.op_id for op in unit.ops}
    present = op_ids & target_ids
    if not present:
        return None if unit.forced else ((),)
    if present != op_ids:
        return None
    choices = [tuple((op, None) for op in unit.ops)]
    if torn and not unit.forced and len(unit.ops) == 1 and unit.tear_points:
        choices.extend(((unit.ops[0], j),) for j in unit.tear_points)
    return tuple(choices)


def replay_combo_count(log, k, world_ids, torn):
    """Return total legacy replay candidate combinations for (log, k, world_ids, torn)."""
    target_ids = set(world_ids)
    counts = []
    for unit in build_units(log, k):
        opts = unit_replay_choices(unit, target_ids, torn)
        if opts is None:
            return 0
        counts.append(len(opts))
    return math.prod(counts)


def list_worlds(log, k, model, torn=False):
    """Return a list of all Worlds at crash point k (section 5)."""
    return list(iter_worlds(log, k, model, torn=torn))


def apply_world(log, world):
    """Apply a world's micro-ops to the durable base in emission order (M3.9-M3.12)."""
    entries = dict(log.base_entries)
    inodes = {ino: (bytearray(data), size) for ino, (data, size) in log.base_inodes}

    for op, torn_at in sorted(world.choices, key=lambda pair: pair[0].op_id):
        if op.kind == "L":
            entries[(op.dir_path, op.name)] = op.target
            if isinstance(op.target, int) and op.target not in inodes:
                inodes[op.target] = (bytearray(), 0)
        elif op.kind == "U":
            entries.pop((op.dir_path, op.name), None)
        elif op.kind == "W":
            data, size = inodes.get(op.inode, (bytearray(), 0))
            payload = op.data
            if torn_at is not None:
                prefix_len = ((op.offset // SECTOR_SIZE) + torn_at) * SECTOR_SIZE - op.offset
                payload = payload[:prefix_len]
            if len(data) < op.offset:
                data.extend(b"\x00" * (op.offset - len(data)))
            end = op.offset + len(payload)
            if len(data) < end:
                data.extend(b"\x00" * (end - len(data)))
            data[op.offset:end] = payload
            inodes[op.inode] = (data, size)
        elif op.kind == "S":
            data, _ = inodes.get(op.inode, (bytearray(), 0))
            if len(data) > op.size:
                del data[op.size:]
            inodes[op.inode] = (data, op.size)

    return entries, inodes


def _read_inode(inodes, inode):
    data, size = inodes.get(inode, (b"", 0))
    if len(data) >= size:
        return bytes(data[:size])
    return bytes(data) + b"\x00" * (size - len(data))


def _resolve_file(entries, path):
    parent, name = split_path(path)
    if not dir_exists(entries, parent):
        return None
    target = entries.get((parent, name))
    return target if isinstance(target, int) else None


def observe(log, world, observes):
    """Compute the observed image tuple for a world (M3.14-M3.16)."""
    entries, inodes = apply_world(log, world)
    result = []
    for item in observes:
        if isinstance(item, str):
            path = validate_path(item, allow_root=False, label="observe file item")
            inode = _resolve_file(entries, path)
            result.append(ABSENT if inode is None else _read_inode(inodes, inode))
        elif isinstance(item, dict) and set(item.keys()) == {"list"}:
            dpath = validate_path(item["list"], allow_root=True, label="observe list item")
            if not dir_exists(entries, dpath):
                result.append(ABSENT)
            else:
                result.append(tuple(sorted(name for d, name in entries if d == dpath)))
        else:
            raise OpLogError(f"invalid observation item {item!r} (M3.15)")
    return tuple(result)


def observed_images(log, k, model, observes, torn=False):
    """Return the set of observed image tuples at crash point k."""
    return {observe(log, world, observes) for world in iter_worlds(log, k, model, torn=torn)}
