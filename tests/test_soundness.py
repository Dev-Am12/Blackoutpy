"""Regression tests for Step 7.7 soundness fixes: (b) shrink, (c) ReadTrap, (d) fsync wrap."""

import os
import unittest

from blackoutpy import check_saver, explore, run_recorded
from blackoutpy.errors import WorkloadError
from blackoutpy.model import load_oplog
from blackoutpy.shrink import shrink_world
from blackoutpy.worlds import World, build_units


class _SaveError(RuntimeError):
    """Application-level wrapper exception raised when fsync fails."""


class SoundnessTests(unittest.TestCase):
    """Red-first tests for strict shrink, ReadTrap inode numbering, and wrapped fsync EIO."""

    def test_b_shrink_strict_finds_shortest_non_monotonic_prefix(self):
        """Non-monotonic predicates failing at {1, 4} or {1, 3} both shrink to prefix 1."""
        oplog = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": "00"}}},
            "calls": [
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "01"}},
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "02"}},
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "03"}},
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "04"}},
            ],
        }
        log = load_oplog(oplog)
        for k, failing_prefixes in ((3, {1, 3}), (4, {1, 4})):
            with self.subTest(k=k, failing_prefixes=failing_prefixes):
                units = build_units(log, k)
                full_world = World(
                    crash_point=k,
                    choices=tuple((op, None) for u in units for op in u.ops),
                )
                res = shrink_world(
                    log,
                    k,
                    full_world,
                    "strict",
                    False,
                    lambda w, _fp=failing_prefixes: len(w.choices) in _fp,
                )
                self.assertFalse(res.hit_cap)
                self.assertEqual(len(res.world.choices), 1)

    def test_c_no_spurious_expansion_from_rebuilt_vfs_inode_renumbering(self):
        """Reading only observed data/b after pruned data/a is unlinked expands nothing."""
        def workload(root):
            a_path = os.path.join(root, "data", "a")
            with open(a_path, "wb") as fh:
                fh.write(b"X")
            os.unlink(a_path)

        def check_only_b(root, _acked):
            with open(os.path.join(root, "data", "b"), "rb") as fh:
                return fh.read() == b"2"

        res = explore(
            workload,
            check_only_b,
            setup={"dirs": ["data"], "files": {"data/a": b"1", "data/b": b"2"}},
            observes=["data/b"],
        )
        self.assertEqual(res.expanded_observes, ())

        # Control: a check that actually reads un-observed data/a still expands via trap.paths.
        def check_reads_a(root, _acked):
            a_path = os.path.join(root, "data", "a")
            if os.path.exists(a_path):
                with open(a_path, "rb") as fh:
                    fh.read()
            return True

        res_exp = explore(
            workload,
            check_reads_a,
            setup={"dirs": ["data"], "files": {"data/a": b"1", "data/b": b"2"}},
            observes=["data/b"],
        )
        self.assertIn("data/a", res_exp.expanded_observes)

    def test_d_wrapped_fsync_error_escapes_and_unrelated_raises(self):
        """Explicit __cause__ and implicit __context__ wrappers reach a verdict; unrelated fails."""
        def make_saver(mode):
            def _save(path, value):
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(str(value))
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except OSError as exc:
                        if mode == "cause":
                            raise _SaveError("sync failed") from exc
                        if mode == "context":
                            raise _SaveError("sync failed")
                if mode == "unrelated":
                    raise ValueError("unrelated failure")
                os.replace(tmp, path)
            return _save

        def _load(path):
            with open(path, encoding="utf-8") as fh:
                return int(fh.read())

        for mode in ("cause", "context"):
            with self.subTest(mode=mode):
                rep = check_saver(make_saver(mode), _load, 1, 2, fsync_fail=1)
                self.assertIn(rep.exit_code, (0, 1))
                self.assertIn("did not catch it", rep.text)

        # Unrelated exception after swallowing EIO is still a WorkloadError.
        with self.assertRaises(WorkloadError) as ctx:
            run_recorded(
                lambda root: make_saver("unrelated")(os.path.join(root, "data", "state.json"), 2),
                dirs=("data",),
                fsync_fail=1,
            )
        self.assertIn("unrelated failure", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
