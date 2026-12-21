"""Replay token decoding, validation, API, and exact failure-block reproduction."""

import base64
import binascii
from itertools import product
import math
import os
import platform
import re

from blackoutpy.errors import EQUAL_OLD_NEW_MSG, UsageError
from blackoutpy.explore import _wrap_checker, build_full_observes
from blackoutpy.json_input import parse_json_text
from blackoutpy.limits import DEFAULT_WORKLOAD_TIMEOUT, time_limit, validate_timeout
from blackoutpy.model import load_oplog
from blackoutpy.report import Report, format_failure_block, oplog_fingerprint
from blackoutpy.vfs import MAX_FILE_SIZE
from blackoutpy.saver import (
    _call_save,
    _detect_order,
    _make_atomicity_check,
    _make_durability_check,
    _record_old_state,
    _sanity_load,
    normalize_setup_files,
)
from blackoutpy.session import ack, run_recorded
from blackoutpy.shrink import is_legal_world
from blackoutpy.worlds import (
    MAX_REPLAY_CANDIDATES,
    World,
    acked_tokens,
    build_units,
    observe,
    unit_replay_choices,
)


_REQUIRED_KEYS = frozenset(("v", "k", "log", "model", "seed", "torn", "world"))
_OPTIONAL_KEYS = frozenset(("ff", "tears"))
_HEX_CHARS = frozenset("0123456789abcdef")
_BASE64URL_RE = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")
MAX_REPLAY_TOKEN_LENGTH = MAX_FILE_SIZE // 16


def _validate_tears(data):
    if "tears" not in data:
        return
    if not data["torn"]:
        raise UsageError("replay token is damaged: key 'tears' is allowed only when torn is true")
    tears = data["tears"]
    if not isinstance(tears, list):
        raise UsageError("replay token is damaged: key 'tears' must be a list of [op_id, tear_point] pairs")
    world_set = set(data["world"])
    seen = set()
    for pair in tears:
        if not isinstance(pair, list) or len(pair) != 2 or not all(_is_plain_int(x) for x in pair):
            raise UsageError("replay token is damaged: key 'tears' entries must be two-int pairs")
        op_id, point = pair
        if op_id < 0 or point < 1:
            raise UsageError("replay token is damaged: key 'tears' entries must have op_id >= 0 and point >= 1")
        if op_id in seen:
            raise UsageError(f"replay token is damaged: key 'tears' has duplicate op id {op_id}")
        if op_id not in world_set:
            raise UsageError(f"replay token is damaged: key 'tears' op id {op_id} is not in 'world'")
        seen.add(op_id)


def _is_plain_int(val):
    return isinstance(val, int) and not isinstance(val, bool)


def decode_replay_token(token):
    """Decode and validate a bp1.<base64url> replay token into a dict."""
    if not isinstance(token, str) or not token.startswith("bp1."):
        raise UsageError("not a replay token: expected text that starts with bp1.")
    if len(token) > MAX_REPLAY_TOKEN_LENGTH:
        raise UsageError(
            f"replay token is damaged: token length exceeds maximum of {MAX_REPLAY_TOKEN_LENGTH} characters"
        )
    body = token[4:]
    if not body:
        raise UsageError("replay token is damaged: empty payload")
    if not _BASE64URL_RE.fullmatch(body) or ("=" in body and len(body) % 4 != 0):
        raise UsageError("replay token is damaged: invalid base64 (non-Base64URL characters or bad padding)")
    padded = body + "=" * (-len(body) % 4)
    try:
        raw = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
        raise UsageError(f"replay token is damaged: invalid base64 ({exc})") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UsageError(f"replay token is damaged: invalid UTF-8 ({exc})") from None
    data = parse_json_text(text, error_prefix="replay token is damaged: invalid JSON")
    if not isinstance(data, dict):
        raise UsageError("replay token is damaged: expected a JSON object")
    if "v" not in data:
        raise UsageError("replay token is damaged: missing key 'v'")
    version = data["v"]
    if not _is_plain_int(version):
        raise UsageError("replay token is damaged: key 'v' must be an integer")
    if version != 1:
        raise UsageError(f"replay token has version {version}; this Blackoutpy reads version 1")
    for key in sorted(_REQUIRED_KEYS):
        if key not in data:
            raise UsageError(f"replay token is damaged: missing key {key!r}")
    extra = sorted(set(data.keys()) - _REQUIRED_KEYS - _OPTIONAL_KEYS)
    if extra:
        raise UsageError(f"replay token is damaged: unexpected key {extra[0]!r}")
    if "ff" in data and (not _is_plain_int(data["ff"]) or data["ff"] < 1):
        raise UsageError("replay token is damaged: key 'ff' must be a positive integer")
    if not _is_plain_int(data["k"]) or data["k"] < 0:
        raise UsageError("replay token is damaged: key 'k' must be a non-negative integer")
    if not _is_plain_int(data["seed"]):
        raise UsageError("replay token is damaged: key 'seed' must be an integer")
    if not isinstance(data["torn"], bool):
        raise UsageError("replay token is damaged: key 'torn' must be a boolean")
    if data["model"] not in ("strict", "relaxed"):
        raise UsageError("replay token is damaged: key 'model' must be 'strict' or 'relaxed'")
    log_fp = data["log"]
    if not isinstance(log_fp, str) or len(log_fp) != 16 or any(c not in _HEX_CHARS for c in log_fp):
        raise UsageError("replay token is damaged: key 'log' must be 16 lowercase hex chars")
    world_ids = data["world"]
    if not isinstance(world_ids, list) or not all(_is_plain_int(x) and x >= 0 for x in world_ids):
        raise UsageError("replay token is damaged: key 'world' must be a list of non-negative ints")
    _validate_tears(data)
    return data


def _single_world_with_tears(log, k, model, torn, units, target_ids, tears):
    tear_map = {op_id: point for op_id, point in tears}
    selected = []
    for unit in units:
        op_ids = {op.op_id for op in unit.ops}
        present = op_ids & target_ids
        if not present:
            if unit.forced:
                return []
            continue
        if present != op_ids:
            return []
        for op in unit.ops:
            point = tear_map.get(op.op_id)
            if point is not None:
                if unit.forced or len(unit.ops) != 1 or point not in unit.tear_points:
                    raise UsageError(
                        f"replay token is damaged: key 'tears' has invalid tear point {point} for op {op.op_id}"
                    )
            selected.append((op, point))
    selected.sort(key=lambda pair: pair[0].op_id)
    cand = World(crash_point=k, choices=tuple(selected))
    return [cand] if is_legal_world(log, k, cand, model, torn=torn) else []


def _candidate_worlds(log, k, model, torn, world_ids, tears=None):
    """Build all legal Worlds at crash point k whose persisted op_ids match world_ids."""
    if k > len(log.calls):
        raise UsageError(f"replay token is damaged: crash point k={k} exceeds log length {len(log.calls)}")
    units = build_units(log, k)
    valid_ids = {op.op_id for u in units for op in u.ops}
    target_ids = set(world_ids)
    unknown = sorted(target_ids - valid_ids)
    if unknown:
        raise UsageError(f"replay token is damaged: world op id {unknown[0]} out of range at k={k}")
    if tears is not None:
        return _single_world_with_tears(log, k, model, torn, units, target_ids, tears)

    options = []
    for unit in units:
        opts = unit_replay_choices(unit, target_ids, torn)
        if opts is None:
            return []
        options.append(opts)

    combo_count = math.prod(len(opt) for opt in options)
    if combo_count > MAX_REPLAY_CANDIDATES:
        raise UsageError(
            f"replay token has too many torn-write combinations to replay "
            f"(more than {MAX_REPLAY_CANDIDATES}); run check again for a fresh token"
        )

    worlds = []
    for combo in product(*options):
        selected = sorted((pair for part in combo for pair in part), key=lambda p: p[0].op_id)
        cand = World(crash_point=k, choices=tuple(selected))
        if is_legal_world(log, k, cand, model, torn=torn):
            worlds.append(cand)
    return worlds


def _fingerprint_mismatch():
    return UsageError(
        "the saver behaves differently from when this token was made "
        "(operation fingerprint differs); run check again to get a fresh token. "
        "If your code iterates over sets of strings, run with PYTHONHASHSEED=0 for both runs. "
        f"Python version here: {platform.python_version()}"
    )


def replay_recorded(token, recorded, properties, *, funcs=(), timeout=DEFAULT_WORKLOAD_TIMEOUT):
    """Verify token against recorded and reproduce the exact failing property block."""
    data = decode_replay_token(token)
    actual_fp = oplog_fingerprint(recorded.oplog)
    if actual_fp != data["log"]:
        raise _fingerprint_mismatch()
    log = load_oplog(recorded.oplog)
    k = data["k"]
    model = data["model"]
    torn = data["torn"]
    seed = data["seed"]
    checks_timeout = None if timeout is None else validate_timeout(timeout) * 4.0
    with time_limit(checks_timeout):
        candidates = _candidate_worlds(log, k, model, torn, data["world"], tears=data.get("tears"))
    if not candidates:
        raise UsageError(
            "replay token is damaged: encoded world is not a legal state for this model"
        )

    observes = build_full_observes(log)
    acked = acked_tokens(log, k)
    cache = {}
    messages = {}

    for prop_name, check_fn in properties.items():
        wrapped = _wrap_checker(prop_name, check_fn, observes, recorded.root, cache, messages, funcs=funcs)
        with time_limit(checks_timeout):
            # Prefer a torn candidate first when torn=True so torn tokens match their exact tear point.
            ordered = sorted(
                candidates,
                key=lambda w: (0 if any(ta is not None for _, ta in w.choices) else 1),
            )
            for world in ordered:
                image = observe(log, world, observes)
                if not wrapped(image, acked):
                    block_lines, detail = format_failure_block(
                        prop_name,
                        log,
                        k,
                        model,
                        torn,
                        world,
                        recorded.oplog,
                        seed,
                        messages.get((image, prop_name, acked), ""),
                        fsync_fail=data.get("ff"),
                    )
                    header = f"replay:     reproduced token {token[:20]}..."
                    text = header + "\n" + "\n".join(block_lines) + "\n"
                    return Report(
                        text=text,
                        exit_code=1,
                        verdicts={},
                        oplog=recorded.oplog,
                        failing_details={prop_name: detail},
                    )
    raise UsageError(
        "the world in this token no longer fails; the load function or the saver changed "
        "in a way the fingerprint does not see"
    )


def replay(token, save, load, old, new, order=None, *, timeout=DEFAULT_WORKLOAD_TIMEOUT, setup_files=None):
    """Replay a bp1 token against save/load using the token's seed and return a Report."""
    if old == new:
        raise UsageError(EQUAL_OLD_NEW_MSG)
    normalize_setup_files(setup_files)
    data = decode_replay_token(token)
    workload_timeout = None if timeout is None else validate_timeout(timeout)
    checks_timeout = None if workload_timeout is None else workload_timeout * 4.0
    seed = data["seed"]
    resolved_order, order_source, _ = _detect_order(save, order)

    base_dirs, base_files, _ = _record_old_state(
        save, load, old, resolved_order, order_source, workload_timeout, checks_timeout, seed,
        setup_files=setup_files,
    )

    def _run_main(root):
        _call_save(save, os.path.join(root, "data", "state.json"), new, resolved_order)
        ack("new")

    main_run = run_recorded(
        _run_main,
        dirs=base_dirs,
        files=base_files,
        funcs=(save, load),
        timeout=workload_timeout,
        seed=seed,
        fsync_fail=data.get("ff"),
    )
    if not main_run.fsync_escaped:
        _sanity_load(
            main_run.vfs, main_run.root, load, new, "save(new)",
            funcs=(save, load), timeout=checks_timeout,
        )
    properties = {
        "ATOMICITY": _make_atomicity_check(load, old, new),
        "DURABILITY": _make_durability_check(load, new),
    }
    return replay_recorded(token, main_run, properties, funcs=(save, load), timeout=workload_timeout)
