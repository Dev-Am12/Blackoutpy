"""Tests for the audit-hook tripwire (step 3.2b)."""

import io
import os
import tempfile
import unittest

from blackoutpy import run_recorded, tripwire
from blackoutpy.errors import UnsupportedCallError


_CAPTURED_FILEIO = {"cls": io.FileIO}
_CAPTURED_RENAME = {"fn": os.rename}

SWALLOWED_SUFFIX = (
    "; the code under test caught this error and carried on, "
    "so any verdict would describe a different program"
)


class TripwireTests(unittest.TestCase):
    """Acceptance C and D for blackoutpy.tripwire."""

    def test_C_direct_fileio_and_hidden_rename_stopped_even_if_swallowed(self):
        """Pre-captured io.FileIO and os.rename trigger tripwire, even when caught."""
        with tempfile.TemporaryDirectory() as tmp:
            escaped = os.path.join(tmp, "escaped.bin")
            src = os.path.join(tmp, "src")
            dst = os.path.join(tmp, "dst")
            with open(src, "wb") as fh:
                fh.write(b"orig")

            def call_fileio(_root):
                with _CAPTURED_FILEIO["cls"](escaped, "w") as fh:
                    fh.write("oops")

            with self.assertRaises(UnsupportedCallError) as ctx1:
                run_recorded(call_fileio)
            self.assertIn("a real file operation escaped the simulation: open", str(ctx1.exception))
            self.assertFalse(os.path.exists(escaped))

            def call_hidden_rename(_root):
                _CAPTURED_RENAME["fn"](src, dst)

            with self.assertRaises(UnsupportedCallError) as ctx2:
                run_recorded(call_hidden_rename)
            self.assertIn("os.rename", str(ctx2.exception))
            self.assertTrue(os.path.exists(src))
            self.assertFalse(os.path.exists(dst))

            def swallow_tripwire(root):
                try:
                    with _CAPTURED_FILEIO["cls"](escaped, "w") as fh:
                        fh.write("oops")
                except Exception:
                    pass
                with open(os.path.join(root, "ok"), "wb") as fh:
                    fh.write(b"ok")

            with self.assertRaises(UnsupportedCallError) as ctx3:
                run_recorded(swallow_tripwire)
            self.assertIn("a real file operation escaped the simulation", str(ctx3.exception))
            self.assertTrue(str(ctx3.exception).endswith(SWALLOWED_SUFFIX))
            self.assertFalse(os.path.exists(escaped))

    def test_D_inert_outside_session_and_installed_once(self):
        """Tripwire is inert outside sessions and installs at most one audit hook."""
        tripwire.ensure_installed()
        first_count = tripwire.hook_install_count()
        for _ in range(5):
            run_recorded(lambda root: open(os.path.join(root, "x"), "wb").close())
        self.assertEqual(tripwire.hook_install_count(), first_count)
        self.assertFalse(tripwire.is_active())

        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "a")
            b = os.path.join(tmp, "b")
            d = os.path.join(tmp, "d")
            with open(a, "wb") as fh:
                fh.write(b"1")
            with io.FileIO(b, "w") as fh:
                fh.write(b"2")
            os.mkdir(d)
            os.rename(a, os.path.join(d, "a"))
            self.assertTrue(os.path.exists(os.path.join(d, "a")))

        # exempt() lets tool code perform real writes even while active.
        with tempfile.TemporaryDirectory() as tmp:
            exempt_file = os.path.join(tmp, "exempt")

            def work_exempt(root):
                with tripwire.exempt():
                    with _CAPTURED_FILEIO["cls"](exempt_file, "w") as fh:
                        fh.write(b"ok")
                with open(os.path.join(root, "v"), "wb") as fh:
                    fh.write(b"v")

            run_recorded(work_exempt)
            self.assertTrue(os.path.exists(exempt_file))


if __name__ == "__main__":
    unittest.main()
