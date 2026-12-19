"""Quick differential tests comparing blackoutpy.enumerate with tools/ref_enumerator.py."""

import importlib.util
from pathlib import Path
import unittest
from unittest import mock

import blackoutpy.enumerate as prod_enum
from blackoutpy.model import SECTOR_SIZE, split_path
import blackoutpy.worlds as prod_worlds


REPO_ROOT = Path(__file__).resolve().parent.parent
TOOL_PATH = REPO_ROOT / "tools" / "diff_reference.py"


def _load_diff_tool():
    """Load tools/diff_reference.py via importlib to satisfy stdlib-only check."""
    spec = importlib.util.spec_from_file_location("diff_reference", TOOL_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {TOOL_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        tool = _load_diff_tool()
        summary = tool.run_diff(300, seed=tool.DEFAULT_SEED)
        self.assertEqual(summary["logs"], 300)
        self.assertGreater(summary["crash_points"], 0)
        self.assertEqual(summary["differences"], 0, msg=str(summary["first_diff"]))

    def test_control_dropping_one_world_is_detected(self):
        """Ensure dropping one observed image makes the diff harness report a difference."""
        tool = _load_diff_tool()
        patched = _drop_one_image_wrapper(prod_enum.enumerate_log)
        with mock.patch.object(prod_enum, "enumerate_log", side_effect=patched):
            summary = tool.run_diff(50, seed=tool.DEFAULT_SEED)
        self.assertGreater(summary["differences"], 0)
        self.assertIsNotNone(summary["first_diff"])

    def test_control_pruning_rename_reachable_inode_is_detected(self):
        """Ensure pruning a rename-reachable inode makes the diff harness report a difference."""
        tool = _load_diff_tool()
        with mock.patch.object(prod_enum, "classify_pruning", side_effect=_ignore_rename_pruner):
            summary = tool.run_diff(100, seed=tool.DEFAULT_SEED)
        self.assertGreater(summary["differences"], 0)
        self.assertIsNotNone(summary["first_diff"])

    def test_control_tuple_order_apply_is_detected_by_namespace_profile(self):
        """Ensure restoring pre-1.5 tuple-order apply is caught by 300 namespace-heavy logs."""
        tool = _load_diff_tool()
        with (
            mock.patch.object(prod_worlds, "apply_world", side_effect=_tuple_order_apply_world),
            mock.patch.object(prod_enum, "_canonical_world", side_effect=_unsorted_world),
        ):
            summary = tool.run_diff(300, seed=tool.DEFAULT_SEED, profile="namespace")
        self.assertGreater(summary["differences"], 0)
        self.assertIsNotNone(summary["first_diff"])
        self.assertEqual(summary["first_diff"]["profile"], "namespace")


if __name__ == "__main__":
    unittest.main()
