"""Red-first tests for Step 7.8 small guards (items 1 to 7)."""

import contextlib
import io
import mmap
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from blackoutpy import cli
from blackoutpy.barriers import MAX_PAIRS, _format_site, barrier_report
from blackoutpy.errors import EQUAL_OLD_NEW_MSG, UnsupportedCallError, UsageError
from blackoutpy.saver import _make_atomicity_check
from blackoutpy.session import VIRTUAL_ROOT, RecordedRun, activate
from blackoutpy.vfs import Vfs


REPO_ROOT = Path(__file__).resolve().parent.parent


class SmallGuardsTests(unittest.TestCase):
    """One test per Step 7.8 guard."""

    def test_1_barriers_format_site_sanitizes_names(self):
        """_format_site escapes newlines and ANSI escape codes in file and function names."""
        out = _format_site("fsync", ("a\nb.py", 7, "fn\x1b[31m"))
        self.assertNotIn("\n", out)
        self.assertNotIn("\x1b", out)
        self.assertIn(r"a\nb.py", out)
        self.assertIn(r"fn\x1b[31m", out)

    def test_2_barriers_reports_truncated_pairs(self):
        """When redundant barrier pairs exceed MAX_PAIRS, one line says how many were tested."""
        # 6 redundant fsync calls on data/tmp before fsyncdir and ack: C(6, 2) = 15 > 10.
        calls = [
            {"call": "create", "path": "data/tmp", "inode": 2},
            {"call": "write", "inode": 2, "offset": 0, "data": {"hex": "41"}},
        ]
        sites = [None, None]
        for i in range(6):
            calls.append({"call": "fsync", "inode": 2})
            sites.append(("s.py", 10 + i, "save"))
        calls.extend([
            {"call": "rename", "src": "data/tmp", "dst": "data/state.json"},
            {"call": "fsyncdir", "path": "data"},
            {"call": "ack", "token": "new"},
        ])
        sites.extend([None, ("s.py", 30, "save"), None])
        oplog = {"setup": {"dirs": ["data"], "files": {"data/state.json": {"hex": "40"}}}, "calls": calls}
        vfs = Vfs(dirs=("data",), files={"data/state.json": b"@"})
        rec = RecordedRun(oplog=oplog, root=VIRTUAL_ROOT, vfs=vfs, calls=calls, sites=tuple(sites))

        def _load(path):
            with open(path, "rb") as fh:
                return fh.read()

        props = {"ATOMICITY": _make_atomicity_check(_load, b"@", b"A")}
        info = barrier_report(rec, props, model="both", torn=False)
        # 6 fsync + 1 fsyncdir are all redundant alone for ATOMICITY: C(7, 2) = 21 > 10.
        expected_line = f"barriers:   tested first {MAX_PAIRS} of 21 redundant barrier pairs"
        self.assertIn(expected_line, info["lines"], msg=info["lines"])

    def test_3_setup_file_checks_size_caps_before_reading(self):
        """_load_setup_files rejects oversized per-file and total inputs before read_bytes()."""
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "big.bin"
            big.write_bytes(b"0123456789ABCDEF")
            small1 = Path(tmp) / "s1.bin"
            small1.write_bytes(b"01234567")
            small2 = Path(tmp) / "s2.bin"
            small2.write_bytes(b"01234567")

            with mock.patch.object(cli, "MAX_FILE_SIZE", 10), mock.patch.object(
                Path, "read_bytes", side_effect=AssertionError("read_bytes must not be called")
            ):
                with self.assertRaises(UsageError) as ctx:
                    cli._load_setup_files([f"big.bin={big}"])  # noqa: SLF001
                self.assertIn("maximum file size", str(ctx.exception))

            with mock.patch.object(cli, "MAX_FILE_SIZE", 100), mock.patch.object(
                cli, "MAX_TOTAL_WRITTEN", 12
            ):
                with self.assertRaises(UsageError) as ctx2:
                    cli._load_setup_files([f"s1.bin={small1}", f"s2.bin={small2}"])  # noqa: SLF001
                self.assertIn("total size", str(ctx2.exception))

    def test_4_replay_refuses_equal_old_and_new(self):
        """replay exits 2 with EQUAL_OLD_NEW_MSG when old == new."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = cli.main([
                "replay", "bp1.dummy", "examples/gallery.py:s1_save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 1}',
            ])
        self.assertEqual(rc, 2)
        self.assertIn(EQUAL_OLD_NEW_MSG, err.getvalue())

    def test_5_sleeping_save_stopped_cleanly_by_timeout(self):
        """time.sleep in save() stops cleanly at --timeout without hard-exit message."""
        with tempfile.TemporaryDirectory() as tmp:
            saver = Path(tmp) / "sleepy.py"
            saver.write_text(
                "import json, time\n"
                "def save(path, value):\n"
                "    time.sleep(15)\n"
                "    with open(path, 'w', encoding='utf-8') as f:\n"
                "        json.dump(value, f)\n"
                "def load(path):\n"
                "    with open(path, encoding='utf-8') as f:\n"
                "        return json.load(f)\n",
                encoding="utf-8",
                newline="\n",
            )
            t0 = time.monotonic()
            proc = subprocess.run(
                [
                    sys.executable, "-m", "blackoutpy", "check",
                    f"{saver}:save", "load",
                    "--old", '{"a": 1}', "--new", '{"a": 2}',
                    "--timeout", "0.5",
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                check=False,
            )
            elapsed = time.monotonic() - t0
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)
            self.assertLess(elapsed, 4.0, msg=f"timeout took {elapsed:.2f}s (expected sliced sleep)")
            self.assertNotIn("the code caught the timeout", proc.stderr)

    def test_6_tripwire_refuses_mmap_new_event(self):
        """Audit event mmap.__new__ raises UnsupportedCallError naming mmap.mmap."""
        orig_mmap = mmap.mmap
        vfs = Vfs(dirs=("data",), files={"data/f": b"abcd"})
        with activate(vfs, root=VIRTUAL_ROOT):
            with self.assertRaises(UnsupportedCallError) as ctx:
                orig_mmap(-1, 4096)
        self.assertIn("mmap.mmap", str(ctx.exception))

    def test_7_open_br_and_tr_modes_read_outside_root(self):
        """open() with 'br' or 'tr' outside the virtual root is allowed as read-only."""
        with tempfile.TemporaryDirectory() as tmp:
            real_file = Path(tmp).resolve() / "hello.txt"
            real_file.write_bytes(b"hello")
            vfs = Vfs(dirs=("data",))
            with activate(vfs, root=VIRTUAL_ROOT):
                with open(real_file, "br") as fh:
                    self.assertEqual(fh.read(), b"hello")
                with open(real_file, "tr", encoding="utf-8") as fh:
                    self.assertEqual(fh.read(), "hello")
                with self.assertRaises(UnsupportedCallError):
                    open(real_file, "r+", encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
