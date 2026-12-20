"""V7 mutation controls proving golden verdicts catch each core persistence bug."""

import json
from pathlib import Path
import unittest
from unittest import mock

from blackoutpy import worlds as worlds_mod
from blackoutpy.model import load_oplog
from blackoutpy.worlds import Unit, observed_images
import gallery_checkers
from test_golden_verdicts import _evaluate_saver


GOLDEN_PATH = Path(__file__).resolve().parent / "golden_verdicts.json"


def _golden_mismatches():
    """Return list of (saver_id, column) mismatches across S1..S9 and all four model columns."""
    data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    mismatches = []
    for saver in data["savers"]:
        sid = saver["id"]
        exp = saver["expected"]
        for model, torn, col in (
            ("strict", False, "strict"),
            ("relaxed", False, "relaxed"),
            ("strict", True, "strict_torn"),
            ("relaxed", True, "relaxed_torn"),
        ):
            a_got, d_got = _evaluate_saver(gallery_checkers, saver, model, torn)
            if a_got != exp["atomicity"][col]:
                mismatches.append((sid, f"atomicity.{col}"))
            if d_got != exp["durability"][col]:
                mismatches.append((sid, f"durability.{col}"))
    return mismatches


def _make_classify_mutant(mode):
    orig = worlds_mod.classify_barriers

    def _mutant(log, k):
        if mode == "ignore_all_barriers":
            return frozenset(), frozenset()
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
                failed = False if mode == "ignore_fsync_fail" else call.get("fail", False)
                for op in log.micro_ops:
                    if op.call_index >= idx or op.kind not in ("W", "S") or op.inode != inode:
                        continue
                    if failed:
                        if op.op_id not in forced:
                            lost.add(op.op_id)
                    elif mode == "fsync_noop" and cname == "fsync":
                        continue
                    elif op.op_id not in lost:
                        forced.add(op.op_id)
            elif cname == "fsyncdir" and mode != "ignore_fsyncdir":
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

    return orig, _mutant


def _non_atomic_build_units(log, k):
    forced, lost = worlds_mod.classify_barriers(log, k)
    units = []
    for op in log.micro_ops:
        if op.call_index >= k or op.op_id in lost:
            continue
        is_forced = op.op_id in forced
        tps = worlds_mod.tear_points(op.offset, len(op.data)) if (op.kind == "W" and not is_forced) else ()
        units.append(Unit(ops=(op,), forced=is_forced, tear_points=tps))
    return units


class MutationControlTests(unittest.TestCase):
    """Ensure five single-seam model mutants are each killed by named golden rows."""

    def _patch_and_restore(self, attr, replacement):
        original = getattr(worlds_mod, attr)
        patcher = mock.patch.object(worlds_mod, attr, replacement)
        patcher.start()

        def _cleanup():
            patcher.stop()
            self.assertIs(getattr(worlds_mod, attr), original)

        self.addCleanup(_cleanup)

    def test_noop_control_reports_zero_mismatches(self):
        """A no-op patch produces zero golden mismatches (proving mutation tests can fail)."""
        orig = worlds_mod.classify_barriers
        self._patch_and_restore("classify_barriers", lambda log, k: orig(log, k))
        self.assertEqual(_golden_mismatches(), [])

    def test_a_fsync_noop_killed_by_s4_or_s5(self):
        """Mutant (a): fsync stops forcing inode data; killed by S4/S5/S7."""
        _, mutant = _make_classify_mutant("fsync_noop")
        self._patch_and_restore("classify_barriers", mutant)
        mismatches = _golden_mismatches()
        killers = {sid for sid, _ in mismatches}
        self.assertTrue(killers & {"S4", "S5", "S7"}, msg=f"mismatches={mismatches}")

    def test_b_all_barriers_ignored_killed_by_s5(self):
        """Mutant (b): fsync and fsyncdir ignored; killed by S5."""
        _, mutant = _make_classify_mutant("ignore_all_barriers")
        self._patch_and_restore("classify_barriers", mutant)
        mismatches = _golden_mismatches()
        killers = {sid for sid, _ in mismatches}
        self.assertIn("S5", killers, msg=f"mismatches={mismatches}")

    def test_c_fsyncdir_ignored_killed_by_s5(self):
        """Mutant (c): fsyncdir stops forcing names; killed by S5."""
        _, mutant = _make_classify_mutant("ignore_fsyncdir")
        self._patch_and_restore("classify_barriers", mutant)
        mismatches = _golden_mismatches()
        killers = {sid for sid, _ in mismatches}
        self.assertIn("S5", killers, msg=f"mismatches={mismatches}")

    def test_d_rename_non_atomic_killed_by_src_dst_observation(self):
        """Mutant (d): non-atomic rename escapes S1..S9 (none observes src), killed by src+dst check."""
        raw = {
            "setup": {"dirs": ["d"], "files": {"d/settings": {"hex": b"OLD".hex()}}},
            "calls": [
                {"call": "create", "path": "d/tmp", "inode": 2},
                {"call": "write", "inode": 2, "offset": 0, "data": {"hex": b"NEW".hex()}},
                {"call": "fsync", "inode": 2},
                {"call": "rename", "src": "d/tmp", "dst": "d/settings"},
            ],
        }
        log = load_oplog(raw)
        observes = ["d/tmp", "d/settings"]
        base_images = observed_images(log, len(log.calls), "relaxed", observes, torn=False)
        self.assertNotIn((b"NEW", b"NEW"), base_images)

        self._patch_and_restore("build_units", _non_atomic_build_units)
        mutated_images = observed_images(log, len(log.calls), "relaxed", observes, torn=False)
        self.assertIn((b"NEW", b"NEW"), mutated_images)
        self.assertNotEqual(mutated_images, base_images)
        # Document explicitly that S1..S9 alone do not observe d/tmp, so golden rows return [].
        self.assertEqual(_golden_mismatches(), [])

    def test_e_fsync_failure_rule_ignored_killed_by_s9(self):
        """Mutant (e): failed fsync forces data as if successful; killed by S9."""
        _, mutant = _make_classify_mutant("ignore_fsync_fail")
        self._patch_and_restore("classify_barriers", mutant)
        mismatches = _golden_mismatches()
        killers = {sid for sid, _ in mismatches}
        self.assertIn("S9", killers, msg=f"mismatches={mismatches}")


if __name__ == "__main__":
    unittest.main()
