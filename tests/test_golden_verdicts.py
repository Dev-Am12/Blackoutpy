"""Golden verdict verification and seeded subset property tests."""

import importlib.util
import json
from pathlib import Path
import random
import unittest

from blackoutpy.model import ABSENT, load_oplog
from blackoutpy.worlds import acked_tokens, list_worlds, observe, observed_images


TESTS_DIR = Path(__file__).resolve().parent
GOLDEN_PATH = TESTS_DIR / "golden_verdicts.json"
CHECKERS_PATH = TESTS_DIR / "gallery_checkers.py"


def _load_gallery_checkers():
    """Load tests/gallery_checkers.py via importlib to satisfy stdlib-only check."""
    spec = importlib.util.spec_from_file_location("gallery_checkers", CHECKERS_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {CHECKERS_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _combine_verdict(strict_v, relaxed_v):
    """Apply docs/MODEL.md M8.2 to strict and relaxed verdicts."""
    if strict_v == "UNSAFE":
        return "UNSAFE"
    if relaxed_v == "UNSAFE":
        return "DEPENDS ON FILESYSTEM"
    return "SAFE"


def _evaluate_saver(checkers, saver, model, torn):
    """Run one saver under a model/torn setting and return (atomicity, durability)."""
    log = load_oplog(saver["oplog"])
    observes = saver["observes"]
    checker = saver["checker"]
    atomicity_ok = True
    durability_ok = True
    for k in range(len(log.calls) + 1):
        acked = acked_tokens(log, k)
        for world in list_worlds(log, k, model, torn=torn):
            image = observe(log, world, observes)
            a_ok, d_ok = checkers.check_image(checker, image, acked, ABSENT)
            if not a_ok:
                atomicity_ok = False
            if not d_ok:
                durability_ok = False
    return (
        "SAFE" if atomicity_ok else "UNSAFE",
        "SAFE" if durability_ok else "UNSAFE",
    )


def _random_small_log(rng):
    """Generate a valid small random operation log with 1..5 calls."""
    setup_files = {"f1": {"hex": (b"A" * 512).hex()}}
    if rng.random() < 0.5:
        setup_files["d/f2"] = {"hex": (b"B" * 600).hex()}
    setup = {"dirs": ["d"], "files": setup_files}
    live_files = list(sorted(setup_files.keys()))
    next_inode = len(setup_files) + 1
    inodes = list(range(1, next_inode))
    calls = []
    num_calls = rng.randint(1, 5)
    for step in range(num_calls):
        options = ["write", "truncate", "fsync", "fsyncdir"]
        if len(live_files) < 4:
            options.append("create")
        if live_files:
            options.append("rename")
            options.append("unlink")
        kind = rng.choice(options)
        if kind == "create":
            path = f"d/n{step}" if rng.random() < 0.5 else f"n{step}"
            calls.append({"call": "create", "path": path, "inode": next_inode})
            live_files.append(path)
            inodes.append(next_inode)
            next_inode += 1
        elif kind == "unlink":
            target = rng.choice(live_files)
            calls.append({"call": "unlink", "path": target})
            live_files.remove(target)
        elif kind == "rename":
            src = rng.choice(live_files)
            dst_pool = [p for p in ("d/r1", "r2", *live_files) if p != src]
            dst = rng.choice(dst_pool)
            calls.append({"call": "rename", "src": src, "dst": dst})
            live_files.remove(src)
            if dst not in live_files:
                live_files.append(dst)
        elif kind == "write":
            ino = rng.choice(inodes)
            offset = rng.choice([0, 200, 512])
            length = rng.choice([0, 3, 600, 1100])
            payload = bytes([rng.randrange(65, 91)]) * length
            calls.append(
                {"call": "write", "inode": ino, "offset": offset, "data": {"hex": payload.hex()}}
            )
        elif kind == "truncate":
            ino = rng.choice(inodes)
            size = rng.choice([0, 128, 512, 1024])
            calls.append({"call": "truncate", "inode": ino, "size": size})
        elif kind == "fsync":
            call = {"call": "fsync", "inode": rng.choice(inodes)}
            if rng.random() < 0.25:
                call["fail"] = True
            calls.append(call)
        elif kind == "fsyncdir":
            calls.append({"call": "fsyncdir", "path": rng.choice(["", "d"])})
    observes = ["f1", "d/f2", "d/r1", "r2", {"list": "d"}]
    return {"setup": setup, "calls": calls}, observes


class GoldenVerdictTests(unittest.TestCase):
    """Compare blackoutpy.model against tests/golden_verdicts.json and subset laws."""

    def test_all_golden_savers_match_expected_verdicts(self):
        """Run S1..S9 across strict, relaxed, strict+torn, and relaxed+torn and check every field."""
        checkers = _load_gallery_checkers()
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        for saver in data["savers"]:
            with self.subTest(saver=saver["id"]):
                a_strict, d_strict = _evaluate_saver(checkers, saver, "strict", False)
                a_relaxed, d_relaxed = _evaluate_saver(checkers, saver, "relaxed", False)
                a_strict_torn, d_strict_torn = _evaluate_saver(checkers, saver, "strict", True)
                a_relaxed_torn, d_relaxed_torn = _evaluate_saver(checkers, saver, "relaxed", True)

                actual = {
                    "atomicity": {
                        "strict": a_strict,
                        "relaxed": a_relaxed,
                        "strict_torn": a_strict_torn,
                        "relaxed_torn": a_relaxed_torn,
                        "verdict": _combine_verdict(a_strict, a_relaxed),
                        "verdict_torn": _combine_verdict(a_strict_torn, a_relaxed_torn),
                    },
                    "durability": {
                        "strict": d_strict,
                        "relaxed": d_relaxed,
                        "strict_torn": d_strict_torn,
                        "relaxed_torn": d_relaxed_torn,
                        "verdict": _combine_verdict(d_strict, d_relaxed),
                        "verdict_torn": _combine_verdict(d_strict_torn, d_relaxed_torn),
                    },
                }
                self.assertEqual(actual, saver["expected"])
                if saver["id"] == "S6":
                    self.assertEqual(actual["atomicity"]["verdict"], "SAFE")
                    self.assertEqual(actual["atomicity"]["verdict_torn"], "DEPENDS ON FILESYSTEM")

    def test_model_subset_laws_on_300_seeded_random_logs(self):
        """Verify strict <= relaxed, relaxed <= relaxed+torn, strict <= strict+torn."""
        rng = random.Random(20261219)
        for seed_idx in range(300):
            raw, observes = _random_small_log(rng)
            log = load_oplog(raw)
            k = len(log.calls)
            strict_imgs = observed_images(log, k, "strict", observes, torn=False)
            strict_torn_imgs = observed_images(log, k, "strict", observes, torn=True)
            relaxed_imgs = observed_images(log, k, "relaxed", observes, torn=False)
            relaxed_torn_imgs = observed_images(log, k, "relaxed", observes, torn=True)

            with self.subTest(log_index=seed_idx):
                self.assertTrue(strict_imgs.issubset(relaxed_imgs))
                self.assertTrue(relaxed_imgs.issubset(relaxed_torn_imgs))
                self.assertTrue(strict_imgs.issubset(strict_torn_imgs))


if __name__ == "__main__":
    unittest.main()
