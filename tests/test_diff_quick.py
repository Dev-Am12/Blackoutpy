"""Quick differential tests comparing blackoutpy.enumerate with tools/ref_enumerator.py."""

import random
import unittest
from unittest import mock

import blackoutpy.enumerate as prod_enum
from blackoutpy.model import SECTOR_SIZE, load_oplog, split_path
import blackoutpy.worlds as prod_worlds
from tools import diff_reference


def _drop_one_image_wrapper(original):
    """Return an enumerate_log wrapper that drops one image when possible."""

    def wrapper(*args, **kwargs):
        results = original(*args, **kwargs)
        for idx, res in enumerate(results):
            if len(res.images) >= 2:
                dropped = frozenset(sorted(res.images, key=repr)[:-1])
                results[idx] = prod_enum.CrashPointResult(
                    crash_point=res.crash_point,
                    images=dropped,
                    world_count=res.world_count,
                    unpruned_world_count=res.unpruned_world_count,
                    worlds_checked=res.worlds_checked,
                    exhaustive=res.exhaustive,
                    search_label=res.search_label,
                    tainted_inodes=res.tainted_inodes,
                    pruned_op_ids=res.pruned_op_ids,
                )
                break
        return results

    return wrapper


def _ignore_rename_pruner(log, k, observes, *, has_recovery=False):
    """Mutant pruner that ignores L ops emitted by rename when computing R(k)."""
    if observes is None or has_recovery:
        return frozenset(), frozenset(), frozenset()
    obs_files = {item for item in observes if isinstance(item, str)}
    reachable = set()
    base_entries = dict(log.base_entries)
    for path in obs_files:
        parent, name = split_path(path)
        target = base_entries.get((parent, name))
        if isinstance(target, int):
            reachable.add(target)
    prunable = set()
    tainted = set()
    for op in log.micro_ops:
        if op.call_index < k and op.kind in ("W", "S") and op.inode not in reachable:
            prunable.add(op.op_id)
            tainted.add(op.inode)
    return frozenset(reachable), frozenset(prunable), frozenset(tainted)


def _tuple_order_apply_world(log, world):
    """Restore pre-1.5 apply_world tuple-order behaviour for the control test only."""
    entries = dict(log.base_entries)
    inodes = {ino: (bytearray(data), size) for ino, (data, size) in log.base_inodes}
    for op, torn_at in world.choices:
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


def _unsorted_world(k, choices):
    """Restore pre-1.5 non-canonical World.choices ordering for the control test only."""
    return prod_worlds.World(crash_point=k, choices=tuple(choices))


class DiffReferenceQuickTests(unittest.TestCase):
    """Run a 300-log diff pass and verify known-bad enumerator controls are caught."""

    def test_quick_300_logs_match_reference(self):
        """Ensure 300 seeded logs produce zero differences against ref_enumerator."""
        summary = diff_reference.run_diff(300, seed=diff_reference.DEFAULT_SEED)
        self.assertEqual(summary["logs"], 300)
        self.assertGreater(summary["crash_points"], 0)
        self.assertEqual(summary["differences"], 0, msg=str(summary["first_diff"]))

    def test_control_dropping_one_world_is_detected(self):
        """Ensure dropping one observed image makes the diff harness report a difference."""
        patched = _drop_one_image_wrapper(prod_enum.enumerate_log)
        with mock.patch.object(prod_enum, "enumerate_log", side_effect=patched):
            summary = diff_reference.run_diff(50, seed=diff_reference.DEFAULT_SEED)
        self.assertGreater(summary["differences"], 0)
        self.assertIsNotNone(summary["first_diff"])

    def test_control_pruning_rename_reachable_inode_is_detected(self):
        """Ensure pruning a rename-reachable inode makes the diff harness report a difference."""
        with mock.patch.object(prod_enum, "classify_pruning", side_effect=_ignore_rename_pruner):
            summary = diff_reference.run_diff(100, seed=diff_reference.DEFAULT_SEED)
        self.assertGreater(summary["differences"], 0)
        self.assertIsNotNone(summary["first_diff"])

    def test_control_tuple_order_apply_is_detected_by_namespace_profile(self):
        """Ensure restoring pre-1.5 tuple-order apply is caught by 40 namespace-heavy logs."""
        with (
            mock.patch.object(prod_worlds, "apply_world", side_effect=_tuple_order_apply_world),
            mock.patch.object(prod_enum, "_canonical_world", side_effect=_unsorted_world),
        ):
            summary = diff_reference.run_diff(40, seed=diff_reference.DEFAULT_SEED, profile="namespace")
        self.assertGreater(summary["differences"], 0)
        self.assertIsNotNone(summary["first_diff"])
        self.assertEqual(summary["first_diff"]["profile"], "namespace")

    def test_coverage_guard_all_calls_barriers_tears_and_control(self):
        """300 quick diff logs cover every call kind, forced units, tears, fsyncdir, and fail."""
        def _collect(num_logs, seed=diff_reference.DEFAULT_SEED):
            rng = random.Random(seed)
            calls = set()
            forced = tearable = fsyncdir = failed_fsync = 0
            for _ in range(num_logs):
                chosen_profile = rng.choice(diff_reference.PROFILES)
                raw_log, _obs = diff_reference.generate_oplog(rng, profile=chosen_profile)
                for call in raw_log["calls"]:
                    calls.add(call["call"])
                    if call["call"] == "fsyncdir":
                        fsyncdir += 1
                    if call.get("fail"):
                        failed_fsync += 1
                loaded = load_oplog(raw_log)
                for k in range(len(loaded.calls) + 1):
                    units = prod_worlds.build_units(loaded, k)
                    if any(u.forced for u in units):
                        forced += 1
                    if any(u.tear_points for u in units):
                        tearable += 1
            return {
                "calls": calls,
                "forced": forced,
                "tearable": tearable,
                "fsyncdir": fsyncdir,
                "failed_fsync": failed_fsync,
            }

        def _missing(cov):
            items = sorted(set(diff_reference.CALL_VOCAB) - cov["calls"])
            if cov["forced"] == 0:
                items.append("forced_unit")
            if cov["tearable"] == 0:
                items.append("torn_world")
            if cov["fsyncdir"] == 0:
                items.append("fsyncdir_call")
            if cov["failed_fsync"] == 0:
                items.append("failed_fsync")
            return items

        cov = _collect(300)
        self.assertEqual(_missing(cov), [], msg=f"missing diff coverage: {_missing(cov)} ({cov})")

        # Known-bad control: stripping 'fsyncdir' from generated logs is caught naming 'fsyncdir'.
        orig_gen = diff_reference.generate_oplog

        def _no_fsyncdir(rng, profile="mixed"):
            raw, obs = orig_gen(rng, profile=profile)
            raw = {"setup": raw["setup"], "calls": [c for c in raw["calls"] if c["call"] != "fsyncdir"]}
            return raw, obs

        with mock.patch.object(diff_reference, "generate_oplog", side_effect=_no_fsyncdir):
            ctrl = _collect(300)
        self.assertIn("fsyncdir", _missing(ctrl))


if __name__ == "__main__":
    unittest.main()
