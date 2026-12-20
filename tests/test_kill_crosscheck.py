"""Tests for tools/kill_crosscheck.py (SIGKILL tests POSIX-only; comparator runs everywhere)."""

import os
from pathlib import Path
import tempfile
import unittest

from blackoutpy.explore import build_full_observes
from blackoutpy.model import load_oplog
from blackoutpy.session import run_recorded
from examples import gallery
from tools import kill_crosscheck


class KillCrosscheckTests(unittest.TestCase):
    """Verify POSIX SIGKILL handshake on S5 with mismatch control, plus image comparator."""

    def test_compare_and_read_real_image_with_control(self):
        """Real directory image matches simulated all-persisted world; dropping one op mismatches."""
        old_bytes = b'{"theme": "dark", "volume": 3}'
        new_bytes = b'{"theme": "light", "volume": 7}'

        def _work(root):
            gallery.s5_save(os.path.join(root, "data", "state.json"), {"theme": "light", "volume": 7})

        recorded = run_recorded(_work, dirs=("data",), files={"data/state.json": old_bytes})
        log = load_oplog(recorded.oplog)
        observes = build_full_observes(log)
        k_end = len(log.calls)
        sim_full = kill_crosscheck.simulated_volatile_image(log, k_end, observes)

        with tempfile.TemporaryDirectory() as tmp:
            real_root = os.path.realpath(tmp)
            data_dir = Path(real_root) / "data"
            data_dir.mkdir()
            (data_dir / "state.json").write_bytes(new_bytes)
            real_img = kill_crosscheck.read_real_image(real_root, observes)
            self.assertEqual(real_img, sim_full)

            # Known-bad control: compare real final state against image missing the rename (k=0).
            sim_k0 = kill_crosscheck.simulated_volatile_image(log, 0, observes)
            self.assertNotEqual(real_img, sim_k0)

    @unittest.skipUnless(os.name == "posix", "POSIX-only: requires SIGKILL and POSIX pipes")
    def test_s5_sigkill_crosscheck_and_known_bad_control(self):
        """Real SIGKILL handshake on S5 matches all boundaries; dropping one op mismatches."""
        ok, message = kill_crosscheck.crosscheck_saver("S5")
        self.assertTrue(ok, msg=message)
        self.assertIn("S5  boundaries", message)
        self.assertIn("match", message)

        # Known-bad control: a stale simulated image for the finished run -> must report mismatch.
        bad_ok, bad_msg = kill_crosscheck.crosscheck_saver("S5", _stale_final_image=True)
        self.assertFalse(bad_ok, msg="control failed: dropped op still matched")
        self.assertIn("MISMATCH", bad_msg)


if __name__ == "__main__":
    unittest.main()
