"""Tests for blackoutpy.explore."""

import os
import unittest
import uuid

from blackoutpy import explore
from blackoutpy.errors import UnsupportedCallError


class ExploreTests(unittest.TestCase):
    """Verify explore() custom checks, twins, sampling verdict, and error propagation."""

    def test_E_two_file_invariant_failure_and_safe_twin(self):
        """Ensure explore() catches a two-file invariant violation and passes the safe twin."""
        def check_pair(root, _acked):
            with open(os.path.join(root, "a"), "rb") as fa:
                a = fa.read()
            with open(os.path.join(root, "b"), "rb") as fb:
                b = fb.read()
            if a != b:
                return f"mismatch: a={a!r} b={b!r}"
            return True

        def unsafe_pair(root):
            with open(os.path.join(root, "a"), "wb") as f:
                f.write(b"2")
                f.flush()
                os.fsync(f.fileno())
            with open(os.path.join(root, "b"), "wb") as f:
                f.write(b"2")
                f.flush()
                os.fsync(f.fileno())

        def safe_noop_same(root):
            with open(os.path.join(root, "a"), "r+b") as f:
                f.write(b"1")
                f.flush()
                os.fsync(f.fileno())
            with open(os.path.join(root, "b"), "r+b") as f:
                f.write(b"1")
                f.flush()
                os.fsync(f.fileno())

        setup = {"dirs": [], "files": {"a": b"1", "b": b"1"}}
        fail_res = explore(unsafe_pair, check_pair, setup=setup, model="strict")
        self.assertEqual(fail_res.exit_code, 1)
        self.assertEqual(fail_res.verdicts["CHECK"].status, "UNSAFE")
        self.assertIn("mismatch", fail_res.violation_messages["CHECK"])

        pass_res = explore(safe_noop_same, check_pair, setup=setup, model="strict")
        self.assertEqual(pass_res.exit_code, 0)
        self.assertEqual(pass_res.verdicts["CHECK"].status, "SAFE")

    def test_E_16_unbuffered_writes_sampled_never_safe(self):
        """Ensure 16 separate unbuffered writes under relaxed are sampled and never say SAFE."""
        def many_writes(root):
            path = os.path.join(root, "big")
            with open(path, "r+b", buffering=0) as f:
                for _ in range(16):
                    f.seek(0)
                    f.write(b"X")

        setup = {"dirs": [], "files": {"big": b"0" * 16}}
        res = explore(
            many_writes,
            lambda _root, _acked: True,
            setup=setup,
            model="relaxed",
            max_states=64,
        )
        verdict = res.verdicts["CHECK"]
        self.assertGreater(verdict.total_world_count, 16384)
        self.assertFalse(verdict.exhaustive)
        self.assertIn("NO FAILURE FOUND", verdict.text)
        self.assertNotIn("SAFE", verdict.text)
        self.assertEqual(res.exit_code, 3)

    def test_blackoutpy_error_in_check_propagates(self):
        """Ensure BlackoutpyError raised inside check() propagates as a tool error."""
        def work(root):
            with open(os.path.join(root, "a"), "wb") as f:
                f.write(b"1")

        def bad_check(root, _acked):
            os.link(os.path.join(root, "a"), os.path.join(root, "b"))

        with self.assertRaises(UnsupportedCallError):
            explore(work, bad_check)

    def test_seed_forwarded_to_run_recorded(self):
        """explore() forwards seed to run_recorded(), so uuid4 names vary by seed and repeat."""
        def work(root):
            name = uuid.uuid4().hex
            with open(os.path.join(root, name), "wb") as f:
                f.write(b"ok")

        def always_ok(_root, _acked):
            return True

        r7_a = explore(work, always_ok, seed=7)
        r7_b = explore(work, always_ok, seed=7)
        r8 = explore(work, always_ok, seed=8)
        self.assertEqual(r7_a.recorded.oplog, r7_b.recorded.oplog)
        self.assertNotEqual(r7_a.recorded.oplog, r8.recorded.oplog)


if __name__ == "__main__":
    unittest.main()
