"""Tests for blackoutpy.saver and examples.gallery (B, D, F, H)."""

import json
import os
from pathlib import Path
import time
import unittest

from blackoutpy import check_saver
from blackoutpy.errors import UnsupportedCallError, UsageError, WorkloadError
from examples import gallery


GOLDEN_PATH = Path(__file__).resolve().parent / "golden_verdicts.json"
SWALLOWED_SUFFIX = (
    "; the code under test caught this error and carried on, "
    "so any verdict would describe a different program"
)


class SaverTests(unittest.TestCase):
    """Verify check_saver on gallery S1..S5, argument order, errors, and runtime."""

    def test_B_H_gallery_s1_to_s5_match_golden_and_run_fast(self):
        """Ensure S1..S5 match golden untorn and torn verdicts under 20 seconds total."""
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        old_val = {"k": 1}
        new_val = {"k": 2}
        start = time.monotonic()

        for sid in ("S1", "S2", "S3", "S4", "S5"):
            entry = next(s for s in data["savers"] if s["id"] == sid)
            _, save_fn = gallery.GALLERY[sid]
            for torn, col_key in ((False, "verdict"), (True, "verdict_torn")):
                with self.subTest(saver=sid, torn=torn):
                    report = check_saver(save_fn, gallery.load, old_val, new_val, torn=torn)
                    self.assertEqual(
                        report.verdicts["ATOMICITY"].text, entry["expected"]["atomicity"][col_key]
                    )
                    self.assertEqual(
                        report.verdicts["DURABILITY"].text, entry["expected"]["durability"][col_key]
                    )
                    expected_exit = 0 if (
                        entry["expected"]["atomicity"][col_key] == "SAFE"
                        and entry["expected"]["durability"][col_key] == "SAFE"
                    ) else 1
                    self.assertEqual(report.exit_code, expected_exit)

        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 20.0, msg=f"check_saver gallery took {elapsed:.2f}s")

    def test_D_argument_order_detection_default_force_and_bad_order(self):
        """Ensure value,path is detected, ambiguous falls back, order= forces, bad raises UsageError."""
        def save_swapped(data, path):
            with open(path, "wb") as f:
                f.write(json.dumps(data).encode("utf-8"))

        rep_swapped = check_saver(save_swapped, gallery.load, {"a": 1}, {"a": 2})
        self.assertIn("argument order: value,path (detected)", rep_swapped.text)

        def save_ambiguous(x, y):
            with open(y, "wb") as f:
                f.write(json.dumps(x).encode("utf-8"))

        with self.assertRaises(UsageError) as ctx:
            check_saver(save_ambiguous, gallery.load, {"a": 1}, {"a": 2})
        self.assertIn("order=", str(ctx.exception))

        rep_forced = check_saver(
            save_ambiguous, gallery.load, {"a": 1}, {"a": 2}, order="value,path"
        )
        self.assertIn("argument order: value,path (forced)", rep_forced.text)

        with self.assertRaises(UsageError):
            check_saver(save_ambiguous, gallery.load, {"a": 1}, {"a": 2}, order="bad")

    def test_F_error_classes_and_no_tracebacks(self):
        """Ensure save/load/refusal/no-write errors raise the right BlackoutpyError without tracebacks."""
        def save_raises(path, value):
            raise RuntimeError("save boom")

        def save_truncate(path, value):
            os.link(path, path + ".x")

        def save_nowhere(path, value):
            return None

        def load_raises(path):
            raise ValueError("corrupt load")

        with self.assertRaises(WorkloadError) as ctx:
            check_saver(save_raises, gallery.load, {"a": 1}, {"a": 2})
        self.assertIn("save boom", str(ctx.exception))
        self.assertNotIn("Traceback", str(ctx.exception))

        with self.assertRaises(UsageError) as ctx:
            check_saver(gallery.s5_save, load_raises, {"a": 1}, {"a": 2})
        self.assertIn("corrupt load", str(ctx.exception))
        self.assertNotIn("Traceback", str(ctx.exception))

        with self.assertRaises(UnsupportedCallError) as ctx:
            check_saver(save_truncate, gallery.load, {"a": 1}, {"a": 2})
        self.assertIn("os.link", str(ctx.exception))
        self.assertNotIn("Traceback", str(ctx.exception))

        with self.assertRaises(WorkloadError) as ctx:
            check_saver(save_nowhere, gallery.load, {"a": 1}, {"a": 2})
        self.assertIn("no file change", str(ctx.exception))
        self.assertNotIn("Traceback", str(ctx.exception))

    def test_E_swallowed_refusal_in_load_raises_with_suffix(self):
        """check_saver with a load() that swallows a refused call raises UnsupportedCallError."""
        refused_name = "os.sync" if hasattr(os, "sync") else "os.path.getmtime"

        def call_refused(path):
            if hasattr(os, "sync"):
                os.sync()
            else:
                os.path.getmtime(path)

        def load_swallows_in_sanity(path):
            try:
                call_refused(path)
            except Exception:
                return {}
            with open(path, "rb") as fh:
                return json.loads(fh.read().decode("utf-8"))

        with self.assertRaises(UnsupportedCallError) as ctx:
            check_saver(gallery.s5_save, load_swallows_in_sanity, {"a": 1}, {"a": 2})
        self.assertIn(refused_name, str(ctx.exception))
        self.assertTrue(str(ctx.exception).endswith(SWALLOWED_SUFFIX), msg=str(ctx.exception))

        # Also cover a load() that only swallows a refusal during exploration (after sanity).
        seen = {"calls": 0}

        def load_swallows_in_explore(path):
            seen["calls"] += 1
            if seen["calls"] > 2:
                try:
                    call_refused(path)
                except Exception:
                    return {}
            with open(path, "rb") as fh:
                return json.loads(fh.read().decode("utf-8"))

        with self.assertRaises(UnsupportedCallError) as ctx2:
            check_saver(gallery.s5_save, load_swallows_in_explore, {"a": 1}, {"a": 2})
        self.assertIn(refused_name, str(ctx2.exception))
        self.assertTrue(str(ctx2.exception).endswith(SWALLOWED_SUFFIX), msg=str(ctx2.exception))

    def test_equal_old_and_new_refused_with_allowed_twin(self):
        """Equal old and new raise UsageError with the exact message; different values run."""
        expected = (
            "old and new are equal: nothing changes, so a lost save cannot be told "
            "from a completed one; pass two different values"
        )
        for val in ({"k": 1}, [1, 2], "same", 42):
            with self.subTest(val=val):
                with self.assertRaises(UsageError) as ctx:
                    check_saver(gallery.s5_save, gallery.load, val, val)
                self.assertEqual(str(ctx.exception), expected)
        # Python equality on JSON values (1 == True).
        with self.assertRaises(UsageError) as ctx_bool:
            check_saver(gallery.s5_save, gallery.load, 1, True)
        self.assertEqual(str(ctx_bool.exception), expected)

        rep = check_saver(gallery.s5_save, gallery.load, {"k": 1}, {"k": 2})
        self.assertEqual(rep.exit_code, 0)
        self.assertEqual(rep.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(rep.verdicts["DURABILITY"].text, "SAFE")


if __name__ == "__main__":
    unittest.main()
