"""Deterministic ddmin shrinker for failing crash worlds (docs/MODEL.md sections 5-8)."""

from dataclasses import dataclass

from blackoutpy.worlds import World, build_units


DEFAULT_SHRINK_CAP = 2000


@dataclass(frozen=True)
class ShrinkResult:
    """Result of shrinking a failing World."""

    world: World
    checks: int
    hit_cap: bool


def _canonical_world(k, choices):
    return World(crash_point=k, choices=tuple(sorted(choices, key=lambda pair: pair[0].op_id)))


def _unit_state(unit, by_id, torn):
    """Return 'skip', 'full', ('tear', j), or None if illegal."""
    present = [op for op in unit.ops if op.op_id in by_id]
    if not present:
        return None if unit.forced else "skip"
    if len(present) == len(unit.ops) and all(by_id[op.op_id][1] is None for op in present):
        return "full"
    if len(present) == 1 and len(unit.ops) == 1 and not unit.forced and torn:
        torn_at = by_id[present[0].op_id][1]
        if torn_at is not None and torn_at in unit.tear_points:
            return ("tear", torn_at)
    return None


def is_legal_world(log, k, world, model, torn=False):
    """Return True iff world is a legal world of model at crash point k."""
    if model not in ("strict", "relaxed") or world.crash_point != k:
        return False
    units = build_units(log, k)
    allowed_ids = {op.op_id for unit in units for op in unit.ops}
    by_id = {}
    for op, torn_at in world.choices:
        if op.op_id not in allowed_ids or op.op_id in by_id:
            return False
        by_id[op.op_id] = (op, torn_at)

    states = []
    for unit in units:
        st = _unit_state(unit, by_id, torn)
        if st is None:
            return False
        states.append(st)

    if model == "strict":
        last_forced = max((i for i, u in enumerate(units) if u.forced), default=-1)
        if any(states[i] != "full" for i in range(last_forced + 1)):
            return False
        seen_end = False
        for i in range(last_forced + 1, len(units)):
            st = states[i]
            if seen_end and st != "skip":
                return False
            if st != "full":
                seen_end = True
    return True


def _build_from_specs(k, forced_ops, unit_specs):
    choices = list(forced_ops)
    for unit, torn_at in unit_specs:
        if torn_at is None:
            choices.extend((op, None) for op in unit.ops)
        else:
            choices.append((unit.ops[0], torn_at))
    return _canonical_world(k, choices)


def _split_chunks(items, n):
    size, rem = divmod(len(items), n)
    chunks = []
    pos = 0
    for i in range(n):
        step = size + (1 if i < rem else 0)
        chunks.append((pos, pos + step))
        pos += step
    return chunks


class _Budget:
    """Tracks predicate checks against max_checks."""

    def __init__(self, log, k, model, torn, still_fails, max_checks):
        self.log = log
        self.k = k
        self.model = model
        self.torn = torn
        self.still_fails = still_fails
        self.max_checks = max_checks
        self.checks = 0
        self.hit_cap = False

    def test(self, candidate):
        if not is_legal_world(self.log, self.k, candidate, self.model, torn=self.torn):
            return False
        if self.checks >= self.max_checks:
            self.hit_cap = True
            return False
        self.checks += 1
        return bool(self.still_fails(candidate))


def _shrink_strict(k, units, by_id, budget):
    last_forced = max((i for i, u in enumerate(units) if u.forced), default=-1)
    forced_ops = [(op, None) for u in units[: last_forced + 1] for op in u.ops]
    free_units = units[last_forced + 1 :]

    full_count = 0
    boundary_tear = None
    for unit in free_units:
        st = _unit_state(unit, by_id, budget.torn)
        if st == "full":
            full_count += 1
        elif isinstance(st, tuple) and st[0] == "tear":
            boundary_tear = st[1]
            break
        else:
            break

    def _make(count, tear_at):
        specs = [(free_units[i], None) for i in range(count)]
        if tear_at is not None and count < len(free_units):
            specs.append((free_units[count], tear_at))
        return _build_from_specs(k, forced_ops, specs)

    best_count, best_tear = full_count, boundary_tear
    # Try dropping a boundary tear first.
    if best_tear is not None:
        cand = _make(best_count, None)
        if budget.test(cand):
            best_tear = None
        elif budget.hit_cap:
            return _make(best_count, best_tear)
        else:
            for j in free_units[best_count].tear_points:
                if j >= best_tear:
                    continue
                if budget.test(_make(best_count, j)):
                    best_tear = j
                    break
                if budget.hit_cap:
                    return _make(best_count, best_tear)

    # Scan upward for the true shortest failing untorn prefix (even if a tear could not drop).
    if best_count > 0:
        for count in range(best_count):
            if budget.test(_make(count, None)):
                best_count = count
                best_tear = None
                break
            if budget.hit_cap:
                return _make(best_count, best_tear)

    return _make(best_count, best_tear)


def _shrink_relaxed(k, units, by_id, budget):
    forced_ops = [(op, None) for u in units if u.forced for op in u.ops]
    chosen = []
    for unit in units:
        if unit.forced:
            continue
        st = _unit_state(unit, by_id, budget.torn)
        if st == "full":
            chosen.append((unit, None))
        elif isinstance(st, tuple) and st[0] == "tear":
            chosen.append((unit, st[1]))

    # Classic deterministic ddmin over chosen unforced units.
    n = 2
    while len(chosen) >= 1:
        if len(chosen) == 1:
            if budget.test(_build_from_specs(k, forced_ops, [])):
                chosen = []
            elif budget.hit_cap:
                return _build_from_specs(k, forced_ops, chosen)
            break
        n = min(n, len(chosen))
        reduced = False
        for start, end in _split_chunks(chosen, n):
            complement = chosen[:start] + chosen[end:]
            if budget.test(_build_from_specs(k, forced_ops, complement)):
                chosen = complement
                n = max(n - 1, 2)
                reduced = True
                break
            if budget.hit_cap:
                return _build_from_specs(k, forced_ops, chosen)
        if not reduced:
            if n >= len(chosen):
                break
            n = min(n * 2, len(chosen))

    # Try shorter legal tear points for any surviving torn unit.
    if budget.torn:
        for idx, (unit, tear_at) in enumerate(list(chosen)):
            if tear_at is None:
                continue
            for j in unit.tear_points:
                if j >= tear_at:
                    continue
                trial = list(chosen)
                trial[idx] = (unit, j)
                if budget.test(_build_from_specs(k, forced_ops, trial)):
                    chosen = trial
                    break
                if budget.hit_cap:
                    return _build_from_specs(k, forced_ops, chosen)

    return _build_from_specs(k, forced_ops, chosen)


def shrink_world(log, k, world, model, torn, still_fails, *, max_checks=DEFAULT_SHRINK_CAP):
    """Shrink a failing legal World deterministically using ddmin within max_checks."""
    if not is_legal_world(log, k, world, model, torn=torn):
        return ShrinkResult(world=world, checks=0, hit_cap=False)
    units = build_units(log, k)
    by_id = {op.op_id: (op, torn_at) for op, torn_at in world.choices}
    budget = _Budget(log, k, model, torn, still_fails, max_checks)
    if model == "strict":
        shrunk = _shrink_strict(k, units, by_id, budget)
    else:
        shrunk = _shrink_relaxed(k, units, by_id, budget)
    if budget.hit_cap:
        return ShrinkResult(
            world=world if shrunk is None else shrunk, checks=budget.checks, hit_cap=True
        )
    return ShrinkResult(world=shrunk, checks=budget.checks, hit_cap=False)
