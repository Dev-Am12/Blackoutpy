"""Tests for VirtualRaw and open_virtual in blackoutpy.rawio."""

import io
import os
import subprocess
import sys
import unittest

from blackoutpy.fds import FakeFds
from blackoutpy.rawio import VIRTUAL_BUFFER_SIZE, VirtualRaw, open_virtual
from blackoutpy.vfs import Vfs, VfsUnsupportedError


class RawIoTests(unittest.TestCase):
    """Verify VirtualRaw modes, positioning, close semantics, leaks, and _io C classes."""

    def test_virtual_raw_modes_match_fileio_and_positions(self):
        """Ensure VirtualRaw mode property matches io.FileIO and append starts at EOF."""
        vfs = Vfs(files={"f": b"hello"})
        fds = FakeFds(vfs)
        cases = [
            ("r", "rb", os.O_RDONLY, True, False, 0),
            ("rb", "rb", os.O_RDONLY, True, False, 0),
            ("r+", "rb+", os.O_RDWR, True, True, 0),
            ("r+b", "rb+", os.O_RDWR, True, True, 0),
            ("w", "wb", os.O_WRONLY | os.O_TRUNC, False, True, 0),
            ("w+b", "rb+", os.O_RDWR | os.O_TRUNC, True, True, 0),
            ("a", "ab", os.O_WRONLY | os.O_APPEND, False, True, 5),
            ("a+b", "ab+", os.O_RDWR | os.O_APPEND, True, True, 5),
        ]
        for mode, expected_mode, flags, readable, writable, _ in cases:
            with self.subTest(mode=mode):
                if mode.startswith("a"):
                    fds_local = FakeFds(Vfs(files={"f": b"hello"}))
                    expected_pos = 5
                else:
                    fds_local = FakeFds(Vfs(files={"f": b"hello"}))
                    expected_pos = 0
                fd = fds_local.open_path("f", flags)
                raw = VirtualRaw(fds_local, fd, mode=mode, closefd=True)
                self.assertEqual(raw.mode, expected_mode)
                self.assertEqual(raw.readable(), readable)
                self.assertEqual(raw.writable(), writable)
                self.assertTrue(raw.seekable())
                self.assertFalse(raw.isatty())
                self.assertEqual(raw.fileno(), fd)
                self.assertEqual(raw.tell(), expected_pos)
                self.assertTrue(raw.closefd)
                raw.close()
                with self.assertRaises(ValueError):
                    raw.tell()
                with self.assertRaises(ValueError):
                    raw.readinto(bytearray(1))
                with self.assertRaises(ValueError):
                    raw.write(b"x")
                with self.assertRaises(ValueError):
                    raw.seek(0)
                with self.assertRaises(ValueError):
                    raw.truncate()

        # Exclusive mode 'x' and 'x+'.
        fd_x = fds.open_path("nx", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        raw_x = VirtualRaw(fds, fd_x, mode="x")
        self.assertEqual(raw_x.mode, "xb")
        raw_x.close()

        fd_xp = fds.open_path("nxp", os.O_RDWR | os.O_CREAT | os.O_EXCL)
        raw_xp = VirtualRaw(fds, fd_xp, mode="x+")
        self.assertEqual(raw_xp.mode, "xb+")
        raw_xp.close()

    def test_truncate_default_name_assignable_and_closefd_false(self):
        """Ensure truncate(None) uses tell(), name is assignable, and closefd=False keeps fd open."""
        vfs = Vfs(files={"f": b"abcdef"})
        fds = FakeFds(vfs)
        fd = fds.open_path("f", os.O_RDWR)
        raw = VirtualRaw(fds, fd, mode="r+b", closefd=False)
        raw.name = "custom/virtual/name"
        self.assertEqual(raw.name, "custom/virtual/name")
        self.assertEqual(raw.seek(3), 3)
        self.assertEqual(raw.truncate(), 3)
        raw.close()
        self.assertEqual(fds.size_of(fd), 3)
        self.assertFalse(raw.closefd)
        fds.close(fd)

    def test_no_descriptor_leak_on_construction_failure(self):
        """Ensure failing VirtualRaw or open_virtual closes any descriptor it owns."""
        vfs = Vfs(files={"f": b"abc"})
        fds = FakeFds(vfs)
        fd = fds.open_path("f", os.O_RDONLY)
        with self.assertRaises(ValueError):
            VirtualRaw(fds, fd, mode="rbt", closefd=True)
        with self.assertRaises(OSError):
            fds.size_of(fd)

        # Real descriptor passed to open_virtual or returned by opener is refused.
        with self.assertRaises(VfsUnsupportedError):
            open_virtual(fds, 0, "rb")
        with self.assertRaises(VfsUnsupportedError):
            open_virtual(fds, "f", "rb", opener=lambda _p, _f: 0)

    def test_open_virtual_uses_c_io_classes_and_never_imports_pyio(self):
        """Ensure returned objects come from _io and _pyio is never imported."""
        self.assertEqual(VIRTUAL_BUFFER_SIZE, 8192)
        vfs = Vfs(files={"r": b"data", "rw": b"data", "t": b"data"})
        fds = FakeFds(vfs)

        f_ro = open_virtual(fds, "r", "rb")
        f_wo = open_virtual(fds, "w", "wb")
        f_rw = open_virtual(fds, "rw", "r+b")
        f_txt = open_virtual(fds, "t", "r", encoding="utf-8")
        try:
            self.assertEqual(type(f_ro).__module__, "_io")
            self.assertEqual(type(f_wo).__module__, "_io")
            self.assertEqual(type(f_rw).__module__, "_io")
            self.assertEqual(type(f_txt).__module__, "_io")
            self.assertEqual(type(f_txt.buffer).__module__, "_io")
            self.assertIsInstance(f_ro, io.BufferedReader)
            self.assertIsInstance(f_wo, io.BufferedWriter)
            self.assertIsInstance(f_rw, io.BufferedRandom)
            self.assertIsInstance(f_txt, io.TextIOWrapper)
        finally:
            for handle in (f_ro, f_wo, f_rw, f_txt):
                handle.close()

        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, blackoutpy.rawio; assert '_pyio' not in sys.modules",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
