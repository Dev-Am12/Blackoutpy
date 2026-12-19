"""Crash-point enumerator with pruning, deterministic sampling, and verdicts (M7-M8)."""

from dataclasses import dataclass
from itertools import product
import random
import re

from blackoutpy.observe import classify_pruning, pruning_active
from blackoutpy.worlds import Unit, World, acked_tokens, build_units, observe, world_count


EXHAUSTIVE_LIMIT = 16384
DEFAULT_MAX_STATES = 1024
DEFAULT_SEED = 0


@dataclass(frozen=True)
class CrashPointResult:
    """Enumeration summary for one crash point k (docs/MODEL.md sections 7.1-7.4)."""

    crash_point: int
    images: frozenset[tuple]
    world_count: int
    unpruned_world_count: int
    worlds_checked: int
    exhaustive: bool
    search_label: str
    tainted_inodes: frozenset[int]
    pruned_op_ids: frozenset[int]


@dataclass(frozen=True)
class PropertyVerdict:
    """Verdict for one property across all crash points (docs/MODEL.md M8.1-M8.3)."""

    status: str
    label: str
    model: str
    torn: bool
    exhaustive: bool
    total_worlds_checked: int
    total_world_count: int
    sampled_crash_points: tuple[tuple[int, int, int], ...]
    crash_point: int | None = None
    failing_world: World | None = None
    failing_image: tuple | None = None
    acked: frozenset[str] = frozenset()

    def __post_init__(self):
        if self.status not in ("FAIL", "PASS-exhaustive", "PASS-sampled"):
            raise ValueError(f"invalid PropertyVerdict status {self.status!r}")
        if self.sampled_crash_points and self.exhaustive:
            raise ValueError("verdict cannot be exhaustive when crash points were sampled")
        if not self.exhaustive and (
            self.status == "PASS-exhaustive" or re.search(r"\bSAFE\b", self.label)
        ):
            raise ValueError("sampled search can never produce a SAFE or PASS-exhaustive verdict")


def _validate_model_and_limits(model, max_states):
    if model not in ("strict", "relaxed"):
        raise ValueError(f"unknown model {model!r}; expected 'strict' or 'relaxed'")
    if isinstance(max_states, bool) or not isinstance(max_states, int) or max_states < 1:
        raise ValueError(f"max_states must be a positive int, got {max_states!r}")


def _filter_unit(unit, prunable_ids):
    """Drop pruned micro-ops from a unit, preserving tear info when applicable."""
    if not prunable_ids:
        return unit
    kept = tuple(op for op in unit.ops if op.op_id not in prunable_ids)
    if not kept:
        return None
    tps = (
        unit.tear_points
        if (len(kept) == 1 and kept[0].kind == "W" and not unit.forced)
        else ()
    )
    return Unit(ops=kept, forced=unit.forced, tear_points=tps)


def _split_active_units(log, k, model, prunable_ids):
    """Compute required prefix and free tail using the FULL list for forced/prefix (M7.9)."""
    full_units = build_units(log, k)
    if model == "strict":
        last_forced = max((i for i, u in enumerate(full_units) if u.forced), default=-1)
        forced_slice = full_units[: last_forced + 1]
        free_slice = full_units[last_forced + 1 :]
    else:
        forced_slice = [u for u in full_units if u.forced]
        free_slice = [u for u in full_units if not u.forced]

    required = tuple(
        (op, None)
        for unit in forced_slice
        for op in unit.ops
        if op.op_id not in prunable_ids
    )
    free_tail = []
    for unit in free_slice:
        filtered = _filter_unit(unit, prunable_ids)
        if filtered is not None:
            free_tail.append(filtered)
    return required, tuple(free_tail)


def _effective_count(free_tail, model, torn):
    if model == "strict":
        count = 1
        for unit in free_tail:
            count += 1 + (len(unit.tear_points) if torn else 0)
        return count
    total = 1
    for unit in free_tail:
        total *= 2 + (len(unit.tear_points) if torn else 0)
    return total


def _canonical_world(k, choices):
    """Build a World whose choices are sorted in ascending emission order (M3.5, section 5)."""
    return World(crash_point=k, choices=tuple(sorted(choices, key=lambda pair: pair[0].op_id)))


def _make_world(k, required, free_tail, spec):
    """Materialise a canonical World from a compact choice specification."""
    selected = list(required)
    for unit, (state, torn_at) in zip(free_tail, spec):
        if state == "full":
            selected.extend((op, None) for op in unit.ops)
        elif state == "tear":
            selected.append((unit.ops[0], torn_at))
    return _canonical_world(k, selected)


def _iter_exhaustive(k, required, free_tail, model, torn):
    if model == "strict":
        for t in range(len(free_tail) + 1):
            prefix = required + tuple((op, None) for u in free_tail[:t] for op in u.ops)
            yield _canonical_world(k, prefix)
            if torn and t < len(free_tail):
                unit = free_tail[t]
                for j in unit.tear_points:
                    yield _canonical_world(k, prefix + ((unit.ops[0], j),))
        return

    options = []
    for unit in free_tail:
        choices = [("skip", None), ("full", None)]
        if torn:
            choices.extend(("tear", j) for j in unit.tear_points)
        options.append(tuple(choices))

    for spec in product(*options):
        yield _make_world(k, required, free_tail, spec)


def _sample_relaxed(k, required, free_tail, torn, max_states, rng):
    n = len(free_tail)
    seen = set()
    extremes = [
        tuple(("skip", None) for _ in range(n)),
        tuple(("full", None) for _ in range(n)),
    ]
    for i in range(n):
        extremes.append(tuple(("full" if idx == i else "skip", None) for idx in range(n)))
    for i in range(n):
        extremes.append(tuple(("skip" if idx == i else "full", None) for idx in range(n)))

    for spec in extremes:
        if len(seen) >= max_states:
            return
        if spec not in seen:
            seen.add(spec)
            yield _make_world(k, required, free_tail, spec)

    unit_choices = []
    for unit in free_tail:
        choices = [("skip", None), ("full", None)]
        if torn:
            choices.extend(("tear", j) for j in unit.tear_points)
        unit_choices.append(choices)

    attempts = 0
    max_attempts = max_states * 8
    while len(seen) < max_states and attempts < max_attempts:
        attempts += 1
        spec = tuple(rng.choice(choices) for choices in unit_choices)
        if spec not in seen:
            seen.add(spec)
            yield _make_world(k, required, free_tail, spec)


def _sample_strict(k, required, free_tail, torn, max_states, rng):
    n = len(free_tail)
    seen = set()
    candidates = [(0, None), (n, None)]
    if n >= 1:
        candidates.extend([(1, None), (n - 1, None)])

    def emit_spec(t, torn_at):
        prefix = required + tuple((op, None) for u in free_tail[:t] for op in u.ops)
        if torn_at is not None:
            return _canonical_world(k, prefix + ((free_tail[t].ops[0], torn_at),))
        return _canonical_world(k, prefix)

    for spec in candidates:
        if len(seen) >= max_states:
            return
        if spec not in seen:
            seen.add(spec)
            yield emit_spec(*spec)

    all_t = range(n + 1)
    attempts = 0
    max_attempts = max_states * 8
    while len(seen) < max_states and attempts < max_attempts:
        attempts += 1
        t = rng.choice(all_t)
        choices = [None]
        if torn and t < n:
            choices.extend(free_tail[t].tear_points)
        spec = (t, rng.choice(choices))
        if spec not in seen:
            seen.add(spec)
            yield emit_spec(*spec)


def _prepare_crash_point(log, k, model, observes, *, torn, has_recovery, prune, pruner, read_observes):
    target_observes = observes if read_observes is None else read_observes
    if target_observes is None:
        raise ValueError("observes (or read_observes) must be provided to compute observed images")
    unpruned_count = world_count(log, k, model, torn=torn)
    if prune and pruning_active(observes, has_recovery=has_recovery):
        pruner_fn = classify_pruning if pruner is None else pruner
        _, prunable_ids, tainted = pruner_fn(log, k, observes, has_recovery=has_recovery)
    else:
        prunable_ids, tainted = frozenset(), frozenset()
    required, free_tail = _split_active_units(log, k, model, prunable_ids)
    effective_count = _effective_count(free_tail, model, torn)
    return target_observes, unpruned_count, effective_count, required, free_tail, prunable_ids, tainted


def _iter_selected_worlds(k, model, torn, required, free_tail, effective_count, max_states, seed):
    exhaustive = effective_count <= EXHAUSTIVE_LIMIT
    if exhaustive:
        return True, _iter_exhaustive(k, required, free_tail, model, torn)
    rng = random.Random(f"{seed}:{k}")
    if model == "strict":
        return False, _sample_strict(k, required, free_tail, torn, max_states, rng)
    return False, _sample_relaxed(k, required, free_tail, torn, max_states, rng)


def enumerate_crash_point(
    log,
    k,
    model,
    observes=None,
    *,
    torn=False,
    has_recovery=False,
    prune=True,
    max_states=DEFAULT_MAX_STATES,
    seed=DEFAULT_SEED,
    pruner=None,
    read_observes=None,
):
    """Enumerate (or sample) crash point k and return a CrashPointResult (M7.1-M7.9)."""
    _validate_model_and_limits(model, max_states)
    target_observes, unpruned_count, effective_count, required, free_tail, prunable_ids, tainted = (
        _prepare_crash_point(
            log,
            k,
            model,
            observes,
            torn=torn,
            has_recovery=has_recovery,
            prune=prune,
            pruner=pruner,
            read_observes=read_observes,
        )
    )
    exhaustive, worlds = _iter_selected_worlds(
        k, model, torn, required, free_tail, effective_count, max_states, seed
    )
    images = set()
    checked = 0
    for world in worlds:
        checked += 1
        images.add(observe(log, world, target_observes))
    label = "exhaustive" if exhaustive else f"sampled {checked} of {effective_count}"
    return CrashPointResult(
        crash_point=k,
        images=frozenset(images),
        world_count=effective_count,
        unpruned_world_count=unpruned_count,
        worlds_checked=checked,
        exhaustive=exhaustive,
        search_label=label,
        tainted_inodes=tainted,
        pruned_op_ids=prunable_ids,
    )


def enumerate_log(
    log,
    model,
    observes=None,
    *,
    torn=False,
    has_recovery=False,
    prune=True,
    max_states=DEFAULT_MAX_STATES,
    seed=DEFAULT_SEED,
    pruner=None,
    read_observes=None,
):
    """Enumerate every crash point k = 0 .. N for an operation log (M7.1)."""
    return [
        enumerate_crash_point(
            log,
            k,
            model,
            observes,
            torn=torn,
            has_recovery=has_recovery,
            prune=prune,
            max_states=max_states,
            seed=seed,
            pruner=pruner,
            read_observes=read_observes,
        )
        for k in range(len(log.calls) + 1)
    ]


def check_property(
    log,
    model,
    observes,
    checker,
    *,
    torn=False,
    has_recovery=False,
    prune=True,
    max_states=DEFAULT_MAX_STATES,
    seed=DEFAULT_SEED,
    pruner=None,
    read_observes=None,
):
    """Evaluate one property over k = 0 .. N and return a sound PropertyVerdict (M8.1-M8.3)."""
    _validate_model_and_limits(model, max_states)
    total_checked = 0
    total_count = 0
    sampled = []

    for k in range(len(log.calls) + 1):
        acked = acked_tokens(log, k)
        target_observes, _, effective_count, required, free_tail, _, _ = _prepare_crash_point(
            log,
            k,
            model,
            observes,
            torn=torn,
            has_recovery=has_recovery,
            prune=prune,
            pruner=pruner,
            read_observes=read_observes,
        )
        exhaustive, worlds = _iter_selected_worlds(
            k, model, torn, required, free_tail, effective_count, max_states, seed
        )
        total_count += effective_count
        checked_here = 0
        seen_images = set()
        for world in worlds:
            checked_here += 1
            total_checked += 1
            image = observe(log, world, target_observes)
            if image in seen_images:
                continue
            seen_images.add(image)
            if not checker(image, acked):
                if not exhaustive:
                    sampled.append((k, checked_here, effective_count))
                return PropertyVerdict(
                    status="FAIL",
                    label=f"UNSAFE under {model}",
                    model=model,
                    torn=torn,
                    exhaustive=not sampled,
                    total_worlds_checked=total_checked,
                    total_world_count=total_count,
                    sampled_crash_points=tuple(sampled),
                    crash_point=k,
                    failing_world=world,
                    failing_image=image,
                    acked=acked,
                )
        if not exhaustive:
            sampled.append((k, checked_here, effective_count))

    all_exhaustive = not sampled
    if all_exhaustive:
        return PropertyVerdict(
            status="PASS-exhaustive",
            label=f"SAFE under {model}",
            model=model,
            torn=torn,
            exhaustive=True,
            total_worlds_checked=total_checked,
            total_world_count=total_count,
            sampled_crash_points=(),
        )
    return PropertyVerdict(
        status="PASS-sampled",
        label=f"NO FAILURE FOUND in {total_checked} sampled worlds (not a proof)",
        model=model,
        torn=torn,
        exhaustive=False,
        total_worlds_checked=total_checked,
        total_world_count=total_count,
        sampled_crash_points=tuple(sampled),
    )
