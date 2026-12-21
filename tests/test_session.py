"""Session tests including real Python S1..S5 matching golden oplogs."""

import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from blackoutpy import ack, run_recorded
from blackoutpy.errors import NondeterminismError, UnsupportedCallError, WorkloadError
from blackoutpy.session import VIRTUAL_ROOT
import golden_savers

SWALLOWED_SUFFIX = (
    "; the code under test caught this error and carried on, "
    "so any verdict would describe a different program"
)


GOLDEN_PATH = Path(__file__).resolve().parent / "golden_verdicts.json"
REAL_OPEN = open


class SessionTests(unittest.TestCase):
    """Verify golden oplog matches, loud failure on bypassed open, sanity, determinism, and ack."""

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
        """Module-level REAL_OPEN is swept safely; a hidden dict alias hits the tripwire."""
        self.assertFalse(os.path.exists(VIRTUAL_ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            before = os.listdir(tmp)

            # Swept module global REAL_OPEN is rebound to virtual open() cleanly.
            def swept_bypass(root):
                target = os.path.join(root, "escape")
                with REAL_OPEN(target, "wb") as f:
                    f.write(b"ok")

            run = run_recorded(swept_bypass)
            self.assertEqual(run.calls[0]["path"], "escape")
            self.assertFalse(os.path.exists(VIRTUAL_ROOT))
            self.assertEqual(os.listdir(tmp), before)

            # Unswept hidden dict alias escapes sweep and is stopped by the tripwire.
            hidden = {"open": REAL_OPEN}

            def hidden_bypass(root):
                target = os.path.join(root, "escape")
                with hidden["open"](target, "wb") as f:
                    f.write(b"oops")

            with self.assertRaises(UnsupportedCallError) as ctx:
                run_recorded(hidden_bypass)
            self.assertIn("a real file operation escaped the simulation: open", str(ctx.exception))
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

    def test_direct_fileio_is_refused_by_classification(self):
        """io.FileIO is classified as REFUSED and cannot write outside the virtual root."""
        with tempfile.TemporaryDirectory() as tmp:
            escaped = os.path.join(tmp, "escaped.bin")

            def work(root):
                with open(os.path.join(root, "virtual"), "wb") as fh:
                    fh.write(b"v")
                with io.FileIO(escaped, "w") as real_fh:
                    real_fh.write(b"real")

            with self.assertRaises(UnsupportedCallError) as ctx:
                run_recorded(work)
            self.assertIn("io.FileIO", str(ctx.exception))
            self.assertFalse(os.path.exists(escaped))

    def test_F16_swallowed_refusals_and_controls(self):
        """Swallowed tool errors raise with suffix; OS errors, unswallowed, and next run work."""
        # A: except Exception swallows refused os.link.
        def swallow_exception(root):
            p = os.path.join(root, "f")
            with open(p, "wb") as fh:
                fh.write(b"1")
            try:
                os.link(p, os.path.join(root, "f2"))
            except Exception:
                pass

        with self.assertRaises(UnsupportedCallError) as ctx_a:
            run_recorded(swallow_exception)
        self.assertIn("os.link", str(ctx_a.exception))
        self.assertTrue(str(ctx_a.exception).endswith(SWALLOWED_SUFFIX), msg=str(ctx_a.exception))

        # B: bare except and except BaseException.
        def swallow_bare(root):
            p = os.path.join(root, "f")
            with open(p, "wb") as fh:
                fh.write(b"1")
            try:
                os.link(p, os.path.join(root, "f2"))
            except:  # noqa: E722
                pass

        with self.assertRaises(UnsupportedCallError) as ctx_b1:
            run_recorded(swallow_bare)
        self.assertTrue(str(ctx_b1.exception).endswith(SWALLOWED_SUFFIX))

        def swallow_base(root):
            p = os.path.join(root, "f")
            with open(p, "wb") as fh:
                fh.write(b"1")
            try:
                os.link(p, os.path.join(root, "f2"))
            except BaseException:
                pass

        with self.assertRaises(UnsupportedCallError) as ctx_b2:
            run_recorded(swallow_base)
        self.assertTrue(str(ctx_b2.exception).endswith(SWALLOWED_SUFFIX))

        # C: swallowed write outside virtual root.
        with tempfile.TemporaryDirectory() as tmp:
            outside = os.path.join(tmp, "out")

            def swallow_outside(root):
                try:
                    with open(outside, "w") as fh:
                        fh.write("x")
                except Exception:
                    pass
                with open(os.path.join(root, "ok"), "wb") as fh:
                    fh.write(b"ok")

            with self.assertRaises(UnsupportedCallError) as ctx_c:
                run_recorded(swallow_outside)
            self.assertTrue(str(ctx_c.exception).endswith(SWALLOWED_SUFFIX))

        # D: twin — swallowing simulated FileNotFoundError succeeds cleanly.
        def swallow_os_error(root):
            try:
                with open(os.path.join(root, "missing"), "rb") as fh:
                    fh.read()
            except FileNotFoundError:
                pass
            with open(os.path.join(root, "ok"), "wb") as fh:
                fh.write(b"ok")

        run_ok = run_recorded(swallow_os_error)
        self.assertEqual(len(run_ok.calls), 2)

        # F: refusal propagating normally keeps original message without suffix.
        def propagate_refusal(root):
            os.link(os.path.join(root, "a"), os.path.join(root, "b"))

        with self.assertRaises(UnsupportedCallError) as ctx_f:
            run_recorded(propagate_refusal)
        self.assertIn("os.link", str(ctx_f.exception))
        self.assertNotIn(SWALLOWED_SUFFIX, str(ctx_f.exception))

        # G: consecutive runs do not leak recorded errors.
        def clean_work(root):
            with open(os.path.join(root, "clean"), "wb") as fh:
                fh.write(b"1")

        run_clean = run_recorded(clean_work)
        self.assertEqual(run_clean.calls[0]["path"], "clean")

        # Also catch swallowed VfsUnsupportedError from directory rename.
        def swallow_dir_rename(root):
            d1 = os.path.join(root, "d1")
            d2 = os.path.join(root, "d2")
            os.mkdir(d1)
            try:
                os.rename(d1, d2)
            except Exception:
                pass

        with self.assertRaises(UnsupportedCallError) as ctx_dr:
            run_recorded(swallow_dir_rename)
        self.assertIn("rename of a directory", str(ctx_dr.exception))
        self.assertTrue(str(ctx_dr.exception).endswith(SWALLOWED_SUFFIX))


if __name__ == "__main__":
    unittest.main()
