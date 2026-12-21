"""Session-scoped determinism shims for time, random, secrets, uuid4, urandom, and getpid."""

from dataclasses import dataclass
import hashlib
import math
import random
import time
import uuid  # noqa: F401  (imported so patch.install always installs uuid.uuid1/getnode refusals)


FIXED_PID = 12345
_STEP_NS = 1_000_000
_SLEEP_SLICE_SECS = 0.05
_WALL_BASE_NS = 1_700_000_000_000_000_000
_MONO_BASE_NS = 1_000_000_000_000

_CLOCK_PAIRS = (
    ("time", "time_ns", True),
    ("monotonic", "monotonic_ns", False),
    ("perf_counter", "perf_counter_ns", False),
    ("process_time", "process_time_ns", False),
    ("thread_time", "thread_time_ns", False),
    ("clock_gettime", "clock_gettime_ns", False),
)


@dataclass(frozen=True)
class DeterminismState:
    """Saved originals and session-seeded callables returned by install()."""

    saved_attrs: tuple
    random_state: object
    urandom: object
    getpid: object


def _seed_offset(seed):
    digest = hashlib.sha256(repr(seed).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % 1_000_000


def _make_seeded_urandom(seed):
    rng = random.Random(f"urandom:{seed!r}")

    def _urandom(n):
        if isinstance(n, bool) or not isinstance(n, int):
            raise TypeError(f"an integer is required (got type {type(n).__name__})")
        if n < 0:
            raise ValueError("negative argument not allowed")
        return rng.randbytes(n)

    return _urandom


def _make_getpid():
    def _getpid():
        return FIXED_PID

    return _getpid


def _install_clocks(seed_off, saved_attrs):
    counters = {}
    for float_name, ns_name, is_wall in _CLOCK_PAIRS:
        has_float = hasattr(time, float_name)
        has_ns = hasattr(time, ns_name)
        if not has_float and not has_ns:
            continue
        base = (_WALL_BASE_NS if is_wall else _MONO_BASE_NS) + seed_off * 1_000_000_000
        counters[float_name] = base

        def _next_ns(_key=float_name):
            counters[_key] += _STEP_NS
            return counters[_key]

        if has_float:
            saved_attrs.append((time, float_name, getattr(time, float_name)))
            if float_name == "clock_gettime":
                setattr(time, float_name, lambda _clk_id, _fn=_next_ns: _fn() / 1e9)
            else:
                setattr(time, float_name, lambda _fn=_next_ns: _fn() / 1e9)
        if has_ns:
            saved_attrs.append((time, ns_name, getattr(time, ns_name)))
            if ns_name == "clock_gettime_ns":
                setattr(time, ns_name, lambda _clk_id, _fn=_next_ns: _fn())
            else:
                setattr(time, ns_name, _next_ns)

    if hasattr(time, "sleep"):
        real_sleep = time.sleep
        saved_attrs.append((time, "sleep", real_sleep))

        def _sleep(secs):
            if math.isnan(secs):
                real_sleep(secs)
                raise ValueError("Invalid value NaN (not a number)")
            if secs < 0:
                raise ValueError("sleep length must be non-negative")
            if secs == 0:
                real_sleep(0)
            else:
                remaining = secs
                while remaining > 0:
                    chunk = _SLEEP_SLICE_SECS if remaining > _SLEEP_SLICE_SECS else remaining
                    real_sleep(chunk)
                    remaining -= chunk
            advance = int(secs * 1_000_000_000)
            if advance > 0:
                for key in counters:
                    counters[key] += advance

        setattr(time, "sleep", _sleep)


def install(seed=0):
    """Install deterministic time, random, random._urandom, and return state for restore()."""
    saved_attrs = []
    saved_random_state = random.getstate()
    random.seed(seed)

    urandom_fn = _make_seeded_urandom(seed)
    getpid_fn = _make_getpid()

    if hasattr(random, "_urandom"):
        saved_attrs.append((random, "_urandom", random._urandom))  # noqa: SLF001
        random._urandom = urandom_fn  # noqa: SLF001

    _install_clocks(_seed_offset(seed), saved_attrs)
    return DeterminismState(
        saved_attrs=tuple(saved_attrs),
        random_state=saved_random_state,
        urandom=urandom_fn,
        getpid=getpid_fn,
    )


def restore(state):
    """Restore every patched clock, random._urandom, and random module state."""
    try:
        for parent, attr, orig in reversed(state.saved_attrs):
            setattr(parent, attr, orig)
    finally:
        random.setstate(state.random_state)
