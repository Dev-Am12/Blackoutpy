"""Tests for blackoutpy.observe and blackoutpy.enumerate (docs/MODEL.md sections 7-8)."""

import importlib.util
from pathlib import Path
import unittest

from blackoutpy.enumerate import (
    EXHAUSTIVE_LIMIT,
    PropertyVerdict,
    _iter_selected_worlds,
    _sample_relaxed,
    _sample_strict,
    check_property,
    enumerate_crash_point,
    enumerate_log,
)
from blackoutpy.model import ABSENT, load_oplog
from blackoutpy.observe import classify_pruning, reachable_inodes


TESTS_DIR = Path(__file__).resolve().parent
SCENARIOS_PATH = TESTS_DIR / "test_model_scenarios.py"


def _load_scenarios():
    """Load scenario table from tests/test_model_scenarios.py via importlib."""
    spec = importlib.util.spec_from_file_location("model_scenarios_mod", SCENARIOS_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {SCENARIOS_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._scenarios()


def _hex(data):
    return {"hex": data.hex()}


def _saver_log(payload, *, with_fsyncs, extra_writes=0):
    """Build an S5-shaped (with_fsyncs=True) or S3-shaped saver log."""
    calls = [{"call": "create", "path": "d/tmp", "inode": 2}]
    if extra_writes > 0:
        for i in range(extra_writes):
            calls.append({"call": "write", "inode": 2, "offset": i * 512, "data": _hex(b"Z" * 512)})
    calls.append({"call": "write", "inode": 2, "offset": 0, "data": _hex(payload)})
    if with_fsyncs:
        calls.append({"call": "fsync", "inode": 2})
    calls.append({"call": "rename", "src": "d/tmp", "dst": "d/settings"})
    if with_fsyncs:
        calls.append({"call": "fsyncdir", "path": "d"})
    calls.append({"call": "ack", "token": "new"})
    return load_oplog(
        {
            "setup": {"dirs": ["d"], "files": {"d/settings": _hex(b"OLD")}},
            "calls": calls,
        }
    )


def _prune_everything_mutant(log, k, observes, *, has_recovery=False):
    """Broken pruner mutant that erroneously prunes every micro-op."""
    if observes is None or has_recovery:
        return frozenset(), frozenset(), frozenset()
    all_ids = frozenset(op.op_id for op in log.micro_ops if op.call_index < k)
    all_inodes = frozenset(op.inode for op in log.micro_ops if op.call_index < k and op.inode is not None)
    return frozenset(), all_ids, all_inodes


def _prune_rename_reachable_mutant(log, k, observes, *, has_recovery=False):
    """Broken pruner mutant that ignores L ops from rename when computing R(k)."""
    if observes is None or has_recovery:
        return frozenset(), frozenset(), frozenset()
    obs_files = {item for item in observes if isinstance(item, str)}
    reachable = set()
    entries = dict(log.base_entries)
    for path in obs_files:
        parent, name = path.rsplit("/", 1) if "/" in path else ("", path)
        target = entries.get((parent, name))
        if isinstance(target, int):
            reachable.add(target)
    prunable = set()
    tainted = set()
    for op in log.micro_ops:
        if op.call_index < k and op.kind in ("W", "S") and op.inode not in reachable:
            prunable.add(op.op_id)
            tainted.add(op.inode)
    return frozenset(reachable), frozenset(prunable), frozenset(tainted)


class EnumerateTests(unittest.TestCase):
    """Verify enumeration, Requirement P pruning, sampling, and verdict soundness."""

    def test_requirement_p_all_scenarios_match_pruned_and_unpruned_M7_9(self):
        """Ensure pruning on and off yield identical image sets for every scenario."""
        for name, setup, calls, model, torn, k, observes, expected in _load_scenarios():
            with self.subTest(scenario=name):
                log = load_oplog({"setup": setup, "calls": calls})
                unpruned = enumerate_crash_point(
                    log, k, model, observes, torn=torn, prune=False
                )
                pruned = enumerate_crash_point(
                    log, k, model, observes, torn=torn, prune=True
                )
                self.assertEqual(pruned.images, unpruned.images)
                self.assertEqual(pruned.images, expected)

    def test_pruner_mutants_fail_requirement_p_M7_8_M7_9(self):
        """Ensure mutants that prune everything or skip rename targets violate Req P."""
        scenarios = _load_scenarios()
        any_everything_diff = False
        for _, setup, calls, model, torn, k, observes, _ in scenarios:
            log = load_oplog({"setup": setup, "calls": calls})
            base = enumerate_crash_point(log, k, model, observes, torn=torn, prune=False)
            mut = enumerate_crash_point(
                log, k, model, observes, torn=torn, prune=True, pruner=_prune_everything_mutant
            )
            if mut.images != base.images:
                any_everything_diff = True
                break
        self.assertTrue(any_everything_diff)

        rename_log = load_oplog(
            {
                "setup": {"dirs": ["d"], "files": {"d/settings": _hex(b"OLD")}},
                "calls": [
                    {"call": "create", "path": "d/tmp", "inode": 2},
                    {"call": "write", "inode": 2, "offset": 0, "data": _hex(b"NEW")},
                    {"call": "rename", "src": "d/tmp", "dst": "d/settings"},
                ],
            }
        )
        base = enumerate_crash_point(rename_log, 3, "relaxed", ["d/settings"], prune=False)
        good = enumerate_crash_point(rename_log, 3, "relaxed", ["d/settings"], prune=True)
        bad = enumerate_crash_point(
            rename_log,
            3,
            "relaxed",
            ["d/settings"],
            prune=True,
            pruner=_prune_rename_reachable_mutant,
        )
        self.assertEqual(good.images, base.images)
        self.assertNotEqual(bad.images, base.images)

    def test_s5_200kb_passes_exhaustively_and_s3_200kb_fails_M7_3(self):
        """Verify S5 200 KB gets exhaustive PASS and S3 200 KB FAILs under relaxed+torn."""
        payload = b"P" * (200 * 1024)
        s5_log = _saver_log(payload, with_fsyncs=True)
        s3_log = _saver_log(payload, with_fsyncs=False)

        def atomicity_ok(image, _acked):
            return image[0] in (b"OLD", payload)

        s5_verdict = check_property(s5_log, "relaxed", ["d/settings"], atomicity_ok, torn=True)
        self.assertEqual(s5_verdict.status, "PASS-exhaustive")
        self.assertTrue(s5_verdict.exhaustive)
        self.assertIn("SAFE", s5_verdict.label)
        self.assertEqual(s5_verdict.sampled_crash_points, ())

        s3_verdict = check_property(s3_log, "relaxed", ["d/settings"], atomicity_ok, torn=True)
        self.assertEqual(s3_verdict.status, "FAIL")
        self.assertEqual(s3_verdict.crash_point, 3)

        # Also verify S3-shaped saver with >16,384 worlds still fails via M7.3 extremes.
        s3_big = _saver_log(payload, with_fsyncs=False, extra_writes=15)
        big_verdict = check_property(
            s3_big, "relaxed", ["d/settings"], atomicity_ok, torn=False, max_states=128, seed=7
        )
        self.assertEqual(big_verdict.status, "FAIL")
        self.assertIsNotNone(big_verdict.failing_world)

    def test_20_free_units_is_sampled_deterministic_and_never_safe_M7_3_M8_3(self):
        """Ensure 20 independent free units sample deterministically and never say SAFE."""
        calls = [{"call": "create", "path": f"f{i}", "inode": i + 1} for i in range(20)]
        observes = [f"f{i}" for i in range(20)]
        log = load_oplog({"setup": {"dirs": [], "files": {}}, "calls": calls})

        r1 = enumerate_crash_point(
            log, 20, "relaxed", observes, max_states=200, seed=42
        )
        r2 = enumerate_crash_point(
            log, 20, "relaxed", observes, max_states=200, seed=42
        )
        self.assertGreater(r1.world_count, EXHAUSTIVE_LIMIT)
        self.assertFalse(r1.exhaustive)
        self.assertEqual(r1.search_label, f"sampled 200 of {2**20}")
        self.assertEqual(r1.images, r2.images)
        self.assertEqual(r1.worlds_checked, 200)

        verdict = check_property(
            log, "relaxed", observes, lambda _img, _ack: True, max_states=200, seed=42
        )
        self.assertEqual(verdict.status, "PASS-sampled")
        self.assertFalse(verdict.exhaustive)
        self.assertNotIn("SAFE", verdict.label)
        self.assertIn("NO FAILURE FOUND", verdict.label)
        self.assertIn("not a proof", verdict.label)

        with self.assertRaises(ValueError):
            PropertyVerdict(
                status="PASS-exhaustive",
                label="SAFE under relaxed",
                model="relaxed",
                torn=False,
                exhaustive=False,
                total_worlds_checked=200,
                total_world_count=2**20,
                sampled_crash_points=((20, 200, 2**20),),
            )

    def test_pruning_disabled_when_observes_none_or_has_recovery_M7_11(self):
        """Ensure pruning turns off when observes is None or has_recovery is True."""
        log = load_oplog(
            {
                "setup": {"dirs": [], "files": {"a": _hex(b"1"), "b": _hex(b"2")}},
                "calls": [{"call": "write", "inode": 2, "offset": 0, "data": _hex(b"X")}],
            }
        )
        _, prunable_none, tainted_none = classify_pruning(log, 1, None)
        self.assertEqual(prunable_none, frozenset())
        self.assertEqual(tainted_none, frozenset())

        _, prunable_rec, tainted_rec = classify_pruning(log, 1, ["a"], has_recovery=True)
        self.assertEqual(prunable_rec, frozenset())
        self.assertEqual(tainted_rec, frozenset())

        res_rec = enumerate_crash_point(
            log, 1, "relaxed", ["a"], has_recovery=True, prune=True
        )
        self.assertEqual(res_rec.tainted_inodes, frozenset())
        self.assertEqual(res_rec.world_count, 2)

    def test_missing_observed_file_reports_tainted_inode_M7_8(self):
        """Ensure a check's unread-by-O target inode is reported as tainted when pruned."""
        log = load_oplog(
            {
                "setup": {"dirs": ["d"], "files": {"d/other": _hex(b"OK"), "d/secret": _hex(b"1")}},
                "calls": [
                    {"call": "write", "inode": 2, "offset": 0, "data": _hex(b"2")},
                    {"call": "fsync", "inode": 2},
                ],
            }
        )
        self.assertEqual(reachable_inodes(log, 2, ["d/other"]), frozenset({1}))
        results = enumerate_log(log, "relaxed", ["d/other"], prune=True)
        self.assertEqual(results[0].tainted_inodes, frozenset())
        self.assertEqual(results[1].tainted_inodes, frozenset({2}))
        self.assertEqual(results[2].tainted_inodes, frozenset({2}))

    def test_strict_pruning_keeps_full_list_last_forced_prefix_M7_9(self):
        """Ensure a forced write on an unobserved inode still forces earlier ops in strict."""
        log = load_oplog(
            {
                "setup": {"dirs": ["d"], "files": {"d/obs": _hex(b"A"), "d/hidden": _hex(b"H")}},
                "calls": [
                    {"call": "write", "inode": 2, "offset": 0, "data": _hex(b"B")},
                    {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"Z")},
                    {"call": "fsync", "inode": 1},
                ],
            }
        )
        unpruned = enumerate_crash_point(log, 3, "strict", ["d/obs"], prune=False)
        pruned = enumerate_crash_point(log, 3, "strict", ["d/obs"], prune=True)
        self.assertEqual(pruned.images, {(b"B",)})
        self.assertEqual(pruned.images, unpruned.images)

    def test_deduplication_and_earliest_failing_crash_point_M7_5_M7_7(self):
        """Ensure duplicate observed images collapse and FAIL picks the earliest k."""
        log = load_oplog(
            {
                "setup": {"dirs": [], "files": {"a": _hex(b"OK")}},
                "calls": [
                    {"call": "truncate", "inode": 1, "size": 0},
                    {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"OK")},
                    {"call": "ack", "token": "done"},
                ],
            }
        )
        res = enumerate_crash_point(log, 2, "strict", ["a"])
        self.assertEqual(res.world_count, 4)
        self.assertEqual(res.images, {(b"OK",), (b"",)})

        verdict = check_property(log, "strict", ["a"], lambda img, _ack: img[0] == b"OK")
        self.assertEqual(verdict.status, "FAIL")
        self.assertEqual(verdict.crash_point, 1)
        self.assertEqual(verdict.failing_image, (b"",))

    def test_absent_path_not_in_tainted_when_pruning_off(self):
        """Ensure ABSENT file resolution still works through enumerate_crash_point."""
        log = load_oplog(
            {
                "setup": {"dirs": [], "files": {}},
                "calls": [{"call": "create", "path": "x", "inode": 1}],
            }
        )
        res = enumerate_crash_point(log, 1, "strict", ["x"])
        self.assertEqual(res.images, {(ABSENT,), (b"",)})

    def test_world_count_threshold_uses_pruned_count_and_reports_unpruned_M7_3(self):
        """Ensure >16,384 unpruned worlds on unobserved inode still run exhaustively."""
        # Code-point order (M3.3): "hidden" is inode 1, "obs" is inode 2.
        calls = [{"call": "write", "inode": 1, "offset": 0, "data": _hex(b"X")} for _ in range(16)]
        log = load_oplog(
            {
                "setup": {"dirs": [], "files": {"obs": _hex(b"OK"), "hidden": _hex(b"H")}},
                "calls": calls,
            }
        )
        res = enumerate_crash_point(log, 16, "relaxed", ["obs"], prune=True)
        self.assertTrue(res.exhaustive)
        self.assertEqual(res.search_label, "exhaustive")
        self.assertEqual(res.world_count, 1)
        self.assertEqual(res.unpruned_world_count, 2**16)
        self.assertGreater(res.unpruned_world_count, EXHAUSTIVE_LIMIT)

    def test_max_states_hard_cap_and_extreme_order_M7_3(self):
        """Ensure max_states caps output strictly and emits extremes in M7.3 order."""
        calls = [{"call": "create", "path": f"f{i}", "inode": i + 1} for i in range(20)]
        observes = [f"f{i}" for i in range(20)]
        log = load_oplog({"setup": {"dirs": [], "files": {}}, "calls": calls})

        res = enumerate_crash_point(log, 20, "relaxed", observes, max_states=3, seed=9)
        self.assertEqual(res.worlds_checked, 3)
        self.assertFalse(res.exhaustive)
        self.assertEqual(res.search_label, f"sampled 3 of {2**20}")

        # Verify exact first 3 relaxed extremes: none, all, unit 0 alone.
        from blackoutpy.worlds import build_units
        import random

        free = tuple(build_units(log, 20))
        relaxed_worlds = list(_sample_relaxed(20, (), free, False, 3, random.Random(9)))
        self.assertEqual([tuple(op.op_id for op, _ in w.choices) for w in relaxed_worlds], [
            (),
            tuple(range(20)),
            (0,),
        ])

        # Verify exact first 4 strict extremes: t=0, t=n, t=1, t=n-1.
        strict_worlds = list(_sample_strict(20, (), free, False, 4, random.Random(9)))
        self.assertEqual([len(w.choices) for w in strict_worlds], [0, 20, 1, 19])

    def test_lost_ops_never_taint_inodes_M7_8(self):
        """Ensure a lost W/S on an unobserved inode does not taint it."""
        # Code-point order (M3.3): "hidden" is inode 1, "obs" is inode 2.
        log = load_oplog(
            {
                "setup": {"dirs": [], "files": {"obs": _hex(b"OK"), "hidden": _hex(b"H")}},
                "calls": [
                    {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"A")},
                    {"call": "fsync", "inode": 1, "fail": True},
                    {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"B")},
                ],
            }
        )
        results = enumerate_log(log, "relaxed", ["obs"], prune=True)
        self.assertEqual(results[1].tainted_inodes, frozenset({1}))
        self.assertEqual(results[2].tainted_inodes, frozenset())
        self.assertEqual(results[3].tainted_inodes, frozenset({1}))

    def test_enumerate_worlds_have_canonical_op_id_order(self):
        """Ensure World.choices yielded by the enumerator are always sorted by op_id."""
        log = load_oplog(
            {
                "setup": {"dirs": ["d1", "d2"], "files": {"d1/s1": _hex(b"AAAA"), "d2/s2": _hex(b"BB")}},
                "calls": [
                    {"call": "rename", "src": "d1/s1", "dst": "r0"},
                    {"call": "mkdir", "path": "d2/m1"},
                    {"call": "truncate", "inode": 1, "size": 6},
                    {"call": "rename", "src": "r0", "dst": "d2/s2"},
                    {"call": "fsyncdir", "path": "d2"},
                ],
            }
        )
        from blackoutpy.enumerate import _prepare_crash_point

        _, _, effective_count, required, free_tail, _, _ = _prepare_crash_point(
            log, 5, "relaxed", ["r0", "d2/s2", "d1/s1"],
            torn=False, has_recovery=False, prune=True, pruner=None, read_observes=None,
        )
        _, worlds = _iter_selected_worlds(5, "relaxed", False, required, free_tail, effective_count, 100, 0)
        for world in worlds:
            ids = [op.op_id for op, _ in world.choices]
            self.assertEqual(ids, sorted(ids))


if __name__ == "__main__":
    unittest.main()
