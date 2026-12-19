"""Differential harness comparing blackoutpy.enumerate against tools/ref_enumerator.py."""

import argparse
import importlib.util
import json
from pathlib import Path
import platform
import random
import sys


REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import blackoutpy.enumerate as prod_enum  # noqa: E402
from blackoutpy.model import ABSENT, load_oplog, split_path  # noqa: E402


DEFAULT_SEED = 20261219
QUICK_LOGS = 1000
FULL_LOGS = 5000
EVIDENCE_PATH = REPO_ROOT / "evidence" / "ref_diff_full.json"
REF_PATH = REPO_ROOT / "tools" / "ref_enumerator.py"

WRITE_SIZES = (1, 3, 600, 1100)
WRITE_OFFSETS = (0, 100, 400, 510, 512, 1020)
TRUNCATE_SIZES = (0, 1, 200, 512, 800, 1200)
PROFILES = ("mixed", "namespace")
NAMESPACE_CALLS = ("rename", "mkdir", "unlink", "rmdir", "fsyncdir", "create")
OTHER_CALLS = ("write", "truncate", "fsync", "fdatasync", "ack")
CALL_VOCAB = NAMESPACE_CALLS + OTHER_CALLS


def _load_reference_module():
    """Load tools/ref_enumerator.py via importlib so stdlib-only check stays clean."""
    spec = importlib.util.spec_from_file_location("ref_enumerator", REF_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {REF_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rand_bytes(rng, length):
    return bytes(rng.randrange(256) for _ in range(length))


def _hex_obj(data):
    return {"hex": data.hex()}


def _is_dir_empty(entries, dpath):
    return not any(split_path(path)[0] == dpath for path in entries)


def _join_path(parent, name):
    return name if parent == "" else f"{parent}/{name}"


def _build_setup(rng, profile="mixed"):
    """Build a valid setup for the mixed (1-2 dirs) or namespace (2-3 dirs) profile."""
    if profile == "namespace":
        setup_dirs = rng.choice((["d1", "d2"], ["d1", "d2", "d3"], ["d1", "d2", "d1/sub"]))
        dir_pool = ["", *setup_dirs]
        file_candidates = [_join_path(d, f"s{i}") for i, d in enumerate(dir_pool)]
        num_files = rng.randint(2, min(3, len(file_candidates)))
    else:
        if rng.random() < 0.5:
            setup_dirs = ["d1"]
        elif rng.random() < 0.5:
            setup_dirs = ["d1", "d2"]
        else:
            setup_dirs = ["d1", "d1/sub"]
        dir_pool = ["", *setup_dirs]
        file_candidates = [_join_path(d, f"s{i}") for i, d in enumerate(dir_pool)]
        num_files = rng.randint(1, 2)

    chosen_files = rng.sample(file_candidates, k=num_files)
    setup_files = {}
    for path in sorted(chosen_files):
        length = rng.choice((0, 3, 512, 700))
        setup_files[path] = _hex_obj(_rand_bytes(rng, length))

    live_dirs = {"", *setup_dirs}
    entries = {}
    for d in setup_dirs:
        entries[d] = ("dir", None)
    inodes = []
    for inode_id, path in enumerate(sorted(setup_files.keys()), start=1):
        entries[path] = ("file", inode_id)
        inodes.append(inode_id)
    return {"dirs": list(setup_dirs), "files": setup_files}, live_dirs, entries, inodes


def _choose_call_kind(rng, profile, entries, live_files, empty_dirs, inodes, last_kind):
    """Choose the next valid call kind according to the active generator profile."""
    allowed_ns = []
    if len(entries) < 8:
        allowed_ns.extend(("create", "mkdir"))
    if live_files:
        allowed_ns.extend(("unlink", "rename", "rename"))
    if empty_dirs:
        allowed_ns.append("rmdir")
    allowed_ns.append("fsyncdir")

    allowed_other = ["ack"]
    if inodes:
        allowed_other.extend(("write", "truncate", "fsync", "fdatasync"))

    if profile == "namespace":
        # Place directory barriers frequently between renames to expose ordering bugs.
        if last_kind == "rename" and rng.random() < 0.35:
            return "fsyncdir"
        if last_kind == "rename" and live_files and rng.random() < 0.45:
            return "rename"
        if rng.random() < 0.80:
            return rng.choice(allowed_ns)
        return rng.choice(allowed_other)

    choices = []
    if len(entries) < 8:
        choices.extend(("create", "mkdir"))
    if live_files:
        choices.extend(("unlink", "rename"))
    if empty_dirs:
        choices.append("rmdir")
    if inodes:
        choices.extend(("write", "truncate", "fsync", "fdatasync"))
    choices.extend(("fsyncdir", "ack"))
    return rng.choice(choices)


def _generate_one_call(
    rng,
    step,
    profile,
    live_dirs,
    entries,
    inodes,
    next_inode,
    touched_files,
    touched_dirs,
    last_kind,
):
    """Generate one valid call from the full M3.2 vocabulary."""
    live_files = sorted(p for p, (k, _) in entries.items() if k == "file")
    empty_dirs = sorted(d for d in live_dirs if d != "" and _is_dir_empty(entries, d))
    ordered_dirs = sorted(live_dirs)

    kind = _choose_call_kind(rng, profile, entries, live_files, empty_dirs, inodes, last_kind)
    if kind == "create":
        parent = rng.choice(ordered_dirs)
        path = _join_path(parent, f"f{step}")
        entries[path] = ("file", next_inode)
        inodes.append(next_inode)
        touched_files.add(path)
        return {"call": "create", "path": path, "inode": next_inode}, next_inode + 1

    if kind == "mkdir":
        parent = rng.choice(ordered_dirs)
        path = _join_path(parent, f"m{step}")
        entries[path] = ("dir", None)
        live_dirs.add(path)
        touched_dirs.add(path)
        return {"call": "mkdir", "path": path}, next_inode

    if kind == "unlink":
        path = rng.choice(live_files)
        del entries[path]
        return {"call": "unlink", "path": path}, next_inode

    if kind == "rmdir":
        path = rng.choice(empty_dirs)
        del entries[path]
        live_dirs.remove(path)
        return {"call": "rmdir", "path": path}, next_inode

    if kind == "rename":
        src = rng.choice(live_files)
        src_parent = split_path(src)[0]
        other_dirs = [d for d in ordered_dirs if d != src_parent]
        other_files = [p for p in live_files if p != src]
        if profile == "namespace":
            # Bias toward cross-directory and overwriting renames.
            if other_files and rng.random() < 0.55:
                dst = rng.choice(other_files)
            else:
                parent = rng.choice(other_dirs if other_dirs else ordered_dirs)
                dst = _join_path(parent, f"r{step}")
        else:
            parent = rng.choice(ordered_dirs)
            new_dst = _join_path(parent, f"r{step}")
            if other_files and rng.random() < 0.5:
                dst = rng.choice(other_files)
            else:
                dst = new_dst
        src_entry = entries.pop(src)
        entries[dst] = src_entry
        touched_files.add(dst)
        return {"call": "rename", "src": src, "dst": dst}, next_inode

    if kind == "write":
        inode = rng.choice(inodes)
        offset = rng.choice(WRITE_OFFSETS)
        length = rng.choice(WRITE_SIZES)
        return {
            "call": "write",
            "inode": inode,
            "offset": offset,
            "data": _hex_obj(_rand_bytes(rng, length)),
        }, next_inode

    if kind == "truncate":
        return {
            "call": "truncate",
            "inode": rng.choice(inodes),
            "size": rng.choice(TRUNCATE_SIZES),
        }, next_inode

    if kind in ("fsync", "fdatasync"):
        call = {"call": kind, "inode": rng.choice(inodes)}
        if rng.random() < 0.25:
            call["fail"] = True
        return call, next_inode

    if kind == "fsyncdir":
        return {"call": "fsyncdir", "path": rng.choice(ordered_dirs)}, next_inode

    return {"call": "ack", "token": rng.choice(("new", f"t{step}"))}, next_inode


def generate_oplog(rng, profile="mixed"):
    """Generate a valid random operation log and observation list from docs/MODEL.md section 3."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}; expected one of {PROFILES}")
    setup, live_dirs, entries, inodes = _build_setup(rng, profile=profile)
    touched_files = set(setup["files"].keys())
    touched_dirs = {"", *setup["dirs"]}
    next_inode = len(inodes) + 1
    num_calls = rng.randint(4, 8) if profile == "namespace" else rng.randint(1, 8)
    calls = []
    last_kind = None
    for step in range(num_calls):
        call, next_inode = _generate_one_call(
            rng,
            step,
            profile,
            live_dirs,
            entries,
            inodes,
            next_inode,
            touched_files,
            touched_dirs,
            last_kind,
        )
        calls.append(call)
        last_kind = call["call"]

    file_pool = sorted(touched_files | {"absent_file"})
    max_obs = 4 if profile == "namespace" else 3
    num_obs_files = rng.randint(1, min(max_obs, len(file_pool)))
    observes = list(rng.sample(file_pool, k=num_obs_files))
    if rng.random() < (0.75 if profile == "namespace" else 0.6):
        dir_pool = sorted(touched_dirs | {"absent_dir"})
        for dpath in rng.sample(dir_pool, k=rng.randint(1, min(2, len(dir_pool)))):
            observes.append({"list": dpath})
    return {"setup": setup, "calls": calls}, observes


def normalize_image(image):
    """Map either ABSENT or None to None so reference and production sets compare equal."""
    return tuple(None if item is ABSENT else item for item in image)


def _encode_item(item):
    if item is None:
        return None
    if isinstance(item, bytes):
        return {"hex": item.hex()}
    return list(item)


def _encode_images(images):
    encoded = [[_encode_item(item) for item in img] for img in images]
    return sorted(encoded, key=lambda row: json.dumps(row, sort_keys=True))


def run_diff(num_logs, seed=DEFAULT_SEED, *, ref_mod=None, profile=None):
    """Compare production enumerate_log (pruning on) against ref_enumerator per crash point."""
    if profile is not None and profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}; expected one of {PROFILES}")
    reference = _load_reference_module() if ref_mod is None else ref_mod
    rng = random.Random(seed)
    crash_points = 0
    differences = 0
    skipped = 0
    profile_counts = {name: 0 for name in PROFILES}
    first_diff = None

    for _ in range(num_logs):
        chosen_profile = rng.choice(PROFILES) if profile is None else profile
        profile_counts[chosen_profile] += 1
        raw_log, observes = generate_oplog(rng, profile=chosen_profile)
        loaded = load_oplog(raw_log)
        for model in ("strict", "relaxed"):
            for torn in (False, True):
                try:
                    ref_per_k = reference.reference_images(raw_log, observes, model, torn)
                except reference.TooManyWorlds:
                    skipped += 1
                    continue

                prod_per_k = prod_enum.enumerate_log(
                    loaded, model, observes, torn=torn, prune=True
                )
                for k, (ref_imgs, prod_res) in enumerate(zip(ref_per_k, prod_per_k)):
                    crash_points += 1
                    norm_ref = {normalize_image(img) for img in ref_imgs}
                    norm_prod = {normalize_image(img) for img in prod_res.images}
                    if norm_ref != norm_prod:
                        differences += 1
                        if first_diff is None:
                            first_diff = {
                                "profile": chosen_profile,
                                "oplog": raw_log,
                                "observes": observes,
                                "model": model,
                                "torn": torn,
                                "crash_point": k,
                                "reference_count": len(norm_ref),
                                "production_count": len(norm_prod),
                                "only_in_reference": _encode_images(norm_ref - norm_prod)[:5],
                                "only_in_production": _encode_images(norm_prod - norm_ref)[:5],
                            }

    return {
        "seed": seed,
        "logs": num_logs,
        "profiles": profile_counts,
        "crash_points": crash_points,
        "differences": differences,
        "skipped": skipped,
        "python_version": platform.python_version(),
        "first_diff": first_diff,
    }


def _write_evidence(summary, path):
    payload = {
        "seed": summary["seed"],
        "logs": summary["logs"],
        "profiles": summary["profiles"],
        "crash_points": summary["crash_points"],
        "differences": summary["differences"],
        "skipped": summary["skipped"],
        "python_version": summary["python_version"],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main(argv=None):
    """CLI entrypoint supporting --quick (1,000 logs) and --full (5,000 logs)."""
    parser = argparse.ArgumentParser(description="Differential test against ref_enumerator.py")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--quick", action="store_true", help="Run 1,000 logs.")
    mode.add_argument("--full", action="store_true", help="Run 5,000 logs and write evidence.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="RNG seed.")
    args = parser.parse_args(argv)

    num_logs = QUICK_LOGS if args.quick else FULL_LOGS
    summary = run_diff(num_logs, seed=args.seed)
    print(
        f"compared {summary['logs']} logs, {summary['crash_points']} crash points, "
        f"{summary['differences']} differences, {summary['skipped']} skipped"
    )
    if args.full and args.seed == DEFAULT_SEED and summary["differences"] == 0:
        _write_evidence(summary, EVIDENCE_PATH)
    if summary["differences"] > 0:
        print(json.dumps(summary["first_diff"], indent=2, sort_keys=True))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
