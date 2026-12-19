"""Session tests including Tripwire A (real Python S1..S5 match golden oplogs)."""

import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from blackoutpy import ack, run_recorded
from blackoutpy.errors import NondeterminismError, WorkloadError
from blackoutpy.session import VIRTUAL_ROOT
import golden_savers


GOLDEN_PATH = Path(__file__).resolve().parent / "golden_verdicts.json"
REAL_OPEN = open


class SessionTests(unittest.TestCase):
    """Verify Tripwire A, loud failure on bypassed open, sanity, determinism, and ack."""

    def test_A_tripwire_real_savers_s1_to_s5_match_golden_oplogs(self):
        """Ensure real Python savers S1..S5 reproduce golden oplogs as canonical JSON."""
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        for sid in ("S1", "S2", "S3", "S4", "S5"):
            with self.subTest(saver=sid):
                entry = next(s for s in data["savers"] if s["id"] == sid)
                setup = entry["oplog"]["setup"]
                files = {p: bytes.fromhex(v["hex"]) for p, v in setup["files"].items()}
                run = run_recorded(golden_savers.SAVERS[sid], dirs=setup["dirs"], files=files)
                self.assertEqual(
                    json.dumps(run.oplog, sort_keys=True),
                    json.dumps(entry["oplog"], sort_keys=True),
                )

    def test_D_real_open_bypass_fails_loudly_and_real_disk_untouched(self):
        """Ensure bypassing interception with a pre-captured real open fails with WorkloadError."""
        self.assertFalse(os.path.exists(VIRTUAL_ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            before = os.listdir(tmp)

            def bypass(root):
                target = os.path.join(root, "escape")
                with REAL_OPEN(target, "wb") as f:
                    f.write(b"oops")

            with self.assertRaises(WorkloadError) as ctx:
                run_recorded(bypass)
            self.assertIsNotNone(ctx.exception.__cause__)
            self.assertFalse(os.path.exists(VIRTUAL_ROOT))
            self.assertEqual(os.listdir(tmp), before)

    def test_E_no_change_sanity_and_nondeterminism_with_twins(self):
        """Ensure no-change raises exact WorkloadError and hidden state raises NondeterminismError."""
        with self.assertRaises(WorkloadError) as ctx:
            run_recorded(lambda _root: None)
        self.assertEqual(
            str(ctx.exception),
            "the workload made no file change under the virtual root",
        )

        with self.assertRaises(WorkloadError) as ctx:
            run_recorded(lambda _root: ack("only_ack"))
        self.assertEqual(
            str(ctx.exception),
            "the workload made no file change under the virtual root",
        )

        # Allowed twin: deterministic write succeeds.
        ok = run_recorded(lambda root: open(os.path.join(root, "ok"), "wb").close())
        self.assertEqual(len(ok.calls), 1)

        counter = {"n": 0}

        def hidden_state(root):
            counter["n"] += 1
            with open(os.path.join(root, f"f{counter['n']}"), "wb") as f:
                f.write(b"x")

        with self.assertRaises(NondeterminismError):
            run_recorded(hidden_state)

    def test_G_ack_recorded_in_session_and_noop_outside(self):
        """Ensure ack() is a silent no-op outside a session and records inside one."""
        self.assertIsNone(ack("outside"))

        def work(root):
            with open(os.path.join(root, "f"), "wb") as f:
                f.write(b"hi")
            ack("inside")

        run = run_recorded(work)
        self.assertIn({"call": "ack", "token": "inside"}, run.oplog["calls"])
        self.assertIsNone(ack("after"))

    def test_known_limitation_direct_fileio_escapes_interception(self):
        """Known limitation until the audit-hook tripwire; invert this test when the tripwire lands."""
        with tempfile.TemporaryDirectory() as tmp:
            escaped = os.path.join(tmp, "escaped.bin")

            def work(root):
                with open(os.path.join(root, "virtual"), "wb") as fh:
                    fh.write(b"v")
                with io.FileIO(escaped, "w") as real_fh:
                    real_fh.write(b"real")

            run_recorded(work)
            self.assertTrue(os.path.exists(escaped))
            self.assertEqual(Path(escaped).read_bytes(), b"real")


if __name__ == "__main__":
    unittest.main()
